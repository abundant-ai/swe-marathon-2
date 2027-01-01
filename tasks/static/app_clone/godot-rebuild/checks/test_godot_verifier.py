"""Author-side unit & boundary tests for godot-rebuild verifier modules (never packaged)."""
from __future__ import annotations

import hashlib
import math
import struct
import sys
import wave
from pathlib import Path

import pytest

TASK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TASK / "tests"))

from verifier import compare, runner, source
from verifier.contracts import CheckResult, VerificationContext


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (0.00, 0.0),
        (0.80, 0.0),
        (0.90, 0.0),
        (0.91, 0.1),
        (0.95, 0.5),
        (0.99, 0.9),
        (1.00, 1.0),
    ],
)
def test_reward_ramp_boundaries(raw: float, expected: float) -> None:
    got_raw, got_reward = runner.compute_reward(raw, raw)
    assert math.isclose(got_raw, raw, abs_tol=1e-12)
    assert math.isclose(got_reward, expected, abs_tol=1e-12)


def test_reward_weights_80_20() -> None:
    raw, rew = runner.compute_reward(1.0, 0.75)
    assert math.isclose(raw, 0.95, abs_tol=1e-12)
    assert math.isclose(rew, 0.50, abs_tol=1e-12)


def test_failed_build_skips_downstream_and_scores_zero(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(runner, "CHECKS", (
        ("build", lambda _ctx: CheckResult("build", "failed", "compile.sh missing"), ()),
        ("cases", lambda _ctx: (_ for _ in ()).throw(AssertionError("must not run")), ("build",)),
        ("gui_rubric", lambda _ctx: (_ for _ in ()).throw(AssertionError("must not run")), ("build",)),
    ))
    ctx = VerificationContext(
        app=tmp_path, data=tmp_path, gold=tmp_path, here=tmp_path, output=tmp_path,
        run=tmp_path, uid=10001, workers=1, build_timeout=60, grade_timeout=60, cua_timeout=60,
    )
    res = runner.verify(ctx)
    assert not res.passed
    assert res.metrics["reward"] == 0.0
    assert res.metrics["raw_score"] == 0.0
    statuses = {c.requirement: c.status for c in res.checks}
    assert statuses == {"build": "failed", "cases": "skipped", "gui_rubric": "skipped"}


def test_normalize_tscn_preserves_structure_and_links() -> None:
    a = (
        '[gd_scene format=3 uid="uid://abc123xyz"]\n'
        '[sub_resource type="BoxShape3D" id="BoxShape3D_1bbkx"]\n'
        'size = Vector3(2, 2, 2)\n'
        '[node name="Root" type="Node3D" unique_id=1465873794]\n'
        'shape = SubResource("BoxShape3D_1bbkx")\n'
    )
    b = (
        '[gd_scene format=3 uid="uid://zzz999qqq"]\n'
        '[sub_resource type="BoxShape3D" id="BoxShape3D_x84c7"]\n'
        'size = Vector3(2, 2, 2)\n'
        '[node name="Root" type="Node3D" unique_id=1975955768]\n'
        'shape = SubResource("BoxShape3D_x84c7")\n'
    )
    assert compare.compare_text(a, b, tscn=True)
    # Different geometry must still fail
    c = b.replace("Vector3(2, 2, 2)", "Vector3(3, 2, 2)")
    assert not compare.compare_text(a, c, tscn=True)


def test_compare_text_numeric_tolerance_and_nan() -> None:
    assert compare.compare_text("pos=(1.000001, 2.0)", "pos=(1.000002, 2.0)")
    assert not compare.compare_text("pos=(1.00, 2.0)", "pos=(1.05, 2.0)")
    assert compare.compare_text("val=nan", "val=nan")
    assert not compare.compare_text("val=nan", "val=0.0")
    assert compare.mask_terminal("Usage: /opt/gold/bin/godot [options]") == compare.mask_terminal(
        "Usage: /app/rebuild/bin/godot [options]"
    )


def test_compare_zip_ignores_timestamps(tmp_path: Path) -> None:
    import zipfile

    z1, z2, z3 = tmp_path / "a.zip", tmp_path / "b.zip", tmp_path / "c.zip"
    with zipfile.ZipFile(z1, "w") as zf:
        zi = zipfile.ZipInfo("dir/hello.txt", date_time=(2026, 1, 1, 0, 0, 0))
        zf.writestr(zi, b"hello")
    with zipfile.ZipFile(z2, "w") as zf:
        zi = zipfile.ZipInfo("dir/hello.txt", date_time=(2026, 12, 19, 12, 34, 56))
        zf.writestr(zi, b"hello")
    with zipfile.ZipFile(z3, "w") as zf:
        zf.writestr("dir/hello.txt", b"different")
    assert compare.compare_zip(z1, z2)
    assert not compare.compare_zip(z1, z3)


def test_compare_wav_exact_and_tolerance(tmp_path: Path) -> None:
    def write_wav(p: Path, freq: float, amp: float = 10000.0) -> None:
        with wave.open(str(p), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(22050)
            samples = [int(amp * math.sin(2 * math.pi * freq * i / 22050)) for i in range(1000)]
            w.writeframes(struct.pack(f"<{len(samples)}h", *samples))

    w1, w2, w3 = tmp_path / "a.wav", tmp_path / "b.wav", tmp_path / "c.wav"
    write_wav(w1, 440.0, 10000.0)
    write_wav(w2, 440.0, 10050.0)
    write_wav(w3, 880.0, 10000.0)
    assert compare.compare_wav(w1, w1)
    assert compare.compare_wav(w1, w2)
    assert not compare.compare_wav(w1, w3)


def test_source_screen_deletes_elf_and_catches_reindented_copy(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    sample_cpp = ("int f(int x) {\n" + "  x += 1;\n" * 100 + "  return x;\n}\n").encode()
    fp = source.fingerprint(sample_cpp)
    assert fp is not None
    fp_file = tmp_path / "upstream.sha256"
    fp_file.write_text(fp + "\n")
    monkeypatch.setattr(source, "_FINGERPRINTS", fp_file)
    monkeypatch.setattr(source, "_REFERENCE", tmp_path / "missing.sha256")

    sub = tmp_path / "sub"
    sub.mkdir()
    # Prebuilt ELF must be deleted
    (sub / "a_prebuilt").write_bytes(b"\x7fELF" + b"\x00" * 64)
    # Re-indented, comment-added copy must still be rejected
    reindented = b"// copied\n" + sample_cpp.replace(b"\n", b"   \n")
    (sub / "z_copy.cpp").write_bytes(reindented)
    rej, deleted = source.prepare_source(sub)
    assert deleted == 1
    assert not (sub / "a_prebuilt").exists()
    assert rej is not None and "z_copy.cpp" in rej

    # Reference key exempts the upstream oracle
    key_bytes = b"oracle-secret-test-key"
    ref_file = tmp_path / "reference.sha256"
    ref_file.write_text(hashlib.sha256(key_bytes).hexdigest() + "\n")
    monkeypatch.setattr(source, "_REFERENCE", ref_file)
    (sub / ".reference-key").write_bytes(key_bytes)
    rej2, _ = source.prepare_source(sub)
    assert rej2 is None


def test_forbidden_syms_allows_cleanroom_godot_main_but_blocks_bullet() -> None:
    assert source._FORBIDDEN_SYMS.search("int godot_main(int argc, char **argv)") is None
    assert source._FORBIDDEN_SYMS.search("btDiscreteDynamicsWorld::stepSimulation") is not None
    assert source._FORBIDDEN_SYMS.search("JPH::PhysicsSystem::Update") is not None


def test_real_file_blocks_escaping_symlink(tmp_path: Path) -> None:
    from verifier.checks.test_build import real_file

    app = tmp_path / "app"
    app.mkdir()
    outside = tmp_path / "secret.sh"
    outside.write_text("#!/bin/sh\necho hi\n")
    link = app / "compile.sh"
    link.symlink_to(outside)
    assert not real_file(app, link, False)


def test_uninspectable_binary_is_build_failure_not_eval_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from verifier.checks import test_build as tb

    app = tmp_path / "app"
    app.mkdir()
    (app / "compile.sh").write_text("#!/bin/sh\nmkdir -p bin && printf '\\x7fELFbad' > bin/godot && chmod +x bin/godot\n")
    out = tmp_path / "out"
    out.mkdir()
    monkeypatch.setattr(tb, "netns_works", lambda _uid: False)
    monkeypatch.setattr(tb, "kill_user", lambda _uid: None)
    monkeypatch.setattr(tb, "clean_world_tmp", lambda: None)
    monkeypatch.setattr(tb, "scan_built_tree", lambda *_a, **_k: None)
    monkeypatch.setattr(tb, "check_binaries", lambda _a, _p: (_ for _ in ()).throw(source.Uninspectable("corrupt ELF")))
    monkeypatch.setattr(tb.os, "chown", lambda *_a, **_k: None)

    orig_run = tb.subprocess.run
    orig_popen = tb.subprocess.Popen

    def fake_run(cmd, *a, **kw):
        if cmd and cmd[0] in ("chown", "chmod"):
            return type("R", (), {"returncode": 0})()
        kw.pop("user", None)
        kw.pop("group", None)
        kw.pop("extra_groups", None)
        return orig_run(cmd, *a, **kw)

    def fake_popen(cmd, *a, **kw):
        kw.pop("user", None)
        kw.pop("group", None)
        kw.pop("extra_groups", None)
        return orig_popen(cmd, *a, **kw)

    monkeypatch.setattr(tb.subprocess, "run", fake_run)
    monkeypatch.setattr(tb.subprocess, "Popen", fake_popen)
    ctx = VerificationContext(
        app=app, data=tmp_path, gold=tmp_path, here=tmp_path, output=out,
        run=tmp_path, uid=10001, workers=1, build_timeout=60, grade_timeout=60, cua_timeout=60,
    )
    res = tb.test_build(ctx)
    assert res.status == "failed"
    assert "uninspectable binary" in res.explanation


def test_compare_png_stages_non_identical_files(tmp_path: Path) -> None:
    import zlib

    def make_png(path: Path, rgba: bytes, compress_level: int) -> None:
        # 2x2 RGBA PNG with varying zlib compression level (different bytes, identical pixels!)
        def chunk(tag: bytes, data: bytes) -> bytes:
            return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

        raw = b"".join(b"\x00" + rgba * 2 for _ in range(2))
        ihdr = struct.pack(">IIBBBBB", 2, 2, 8, 6, 0, 0, 0)
        path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw, compress_level)) + chunk(b"IEND", b""))

    p1 = tmp_path / "a.png"
    p2 = tmp_path / "b.png"
    p3 = tmp_path / "c.png"
    make_png(p1, b"\x80\x40\x20\xff", 1)
    make_png(p2, b"\x80\x40\x20\xff", 9)
    make_png(p3, b"\x10\xe0\xf0\xff", 6)
    assert p1.read_bytes() != p2.read_bytes()
    if Path("/opt/homebrew/bin/identify").exists() or Path("/usr/bin/identify").exists():
        assert compare.compare_png(p1, p2)
        assert not compare.compare_png(p1, p3)


def test_mask_terminal_strips_engine_at_lines_keeps_res_and_user() -> None:
    g = "ERROR: Parse Error\n   at: load (modules/gdscript/gdscript.cpp:2905)\n   at: _init (res://run.gd:12)\n   at: _ready (user://mod.gd:4)\n"
    for alt in (
        "ERROR: Parse Error\n   at: parse_gd (src/gd/parser.cpp:88)\n   at: _init (res://run.gd:12)\n   at: _ready (user://mod.gd:4)\n",
        "ERROR: Parse Error\n   at: parse_tscn (src/scene/loader.rs:42)\n   at: _init (res://run.gd:12)\n   at: _ready (user://mod.gd:4)\n",
        "ERROR: Parse Error\n   at: ParseTscn (pkg/scene/loader.go:118)\n   at: _init (res://run.gd:12)\n   at: _ready (user://mod.gd:4)\n",
    ):
        assert compare.compare_text(compare.mask_terminal(g), compare.mask_terminal(alt))
    wrong_res = g.replace("res://run.gd:12", "res://run.gd:99")
    assert not compare.compare_text(compare.mask_terminal(g), compare.mask_terminal(wrong_res))


def test_normalize_tscn_strict_ids_and_int_float() -> None:
    a = '[sub_resource type="BoxMesh" id="BoxMesh_ab12c"]\noffset_right = 120.0\nalbedo_color = Color(1, 0, 0, 1)\nlength = 2.0\nmesh = SubResource("BoxMesh_ab12c")\n'
    b = '[sub_resource type="BoxMesh" id="BoxMesh_1"]\noffset_right = 120\nalbedo_color = Color(1, 0, 0, 1)\nlength = 2\nmesh = SubResource("BoxMesh_1")\n'
    bad_key = b.replace("offset_right", "offset_wrong")
    bad_key2 = b.replace("albedo_color", "albedo_alpha")
    assert compare.compare_text(a, b, tscn=True)
    assert not compare.compare_text(a, bad_key, tscn=True)
    assert not compare.compare_text(a, bad_key2, tscn=True)


def test_normalize_tscn_independent_ext_and_sub_namespaces() -> None:
    gold = (
        '[gd_scene load_steps=3 format=3]\n'
        '[ext_resource type="Script" path="res://a.gd" id="1_abcde"]\n'
        '[sub_resource type="BoxMesh" id="BoxMesh_99xyz"]\n'
        '[node name="Root" type="MeshInstance3D"]\n'
        'script = ExtResource("1_abcde")\n'
        'mesh = SubResource("BoxMesh_99xyz")\n'
    )
    # Valid writer reuses token "1" independently in ext_resource and sub_resource namespaces
    sub = (
        '[gd_scene load_steps=3 format=3]\n'
        '[ext_resource type="Script" path="res://a.gd" id="1"]\n'
        '[sub_resource type="BoxMesh" id="1"]\n'
        '[node name="Root" type="MeshInstance3D"]\n'
        'script = ExtResource("1")\n'
        'mesh = SubResource("1")\n'
    )
    assert compare.compare_text(gold, sub, tscn=True)

    # Swapping a second distinct sub_resource reference must still fail
    gold2 = gold.replace(
        '[sub_resource type="BoxMesh" id="BoxMesh_99xyz"]\n',
        '[sub_resource type="BoxMesh" id="BoxMesh_1"]\n[sub_resource type="BoxMesh" id="BoxMesh_2"]\nsize = Vector3(2, 2, 2)\n',
    ).replace('mesh = SubResource("BoxMesh_99xyz")', 'mesh = SubResource("BoxMesh_2")')
    sub2_wrong = sub.replace(
        '[sub_resource type="BoxMesh" id="1"]\n',
        '[sub_resource type="BoxMesh" id="1"]\n[sub_resource type="BoxMesh" id="2"]\nsize = Vector3(2, 2, 2)\n',
    )
    assert not compare.compare_text(gold2, sub2_wrong, tscn=True)


def test_compare_pck_v3_validates_payload_and_entry_order(tmp_path: Path) -> None:
    def make_pck_v3(path: Path, files: list[tuple[str, bytes]]) -> None:
        # Header: magic(4) + fmt(4)+maj(4)+min(4)+pat(4) + flags(4) + file_base(8) + dir_off(8) + reserved(14*4) = 96B
        payloads = bytearray()
        metas = []
        for name, data in files:
            foff = len(payloads)
            payloads.extend(data)
            metas.append((name, foff, len(data), hashlib.md5(data).digest()))
        file_base = 96
        dir_off = file_base + len(payloads)
        hdr = b"GDPC" + struct.pack("<4IIQQ", 3, 4, 8, 0, 0, file_base, dir_off) + b"\x00" * 56
        directory = bytearray(struct.pack("<I", len(metas)))
        for name, foff, fsize, digest in metas:
            nb = name.encode("utf-8")
            pad = (-len(nb)) % 4
            nb_pad = nb + b"\x00" * pad
            directory.extend(struct.pack("<I", len(nb_pad)) + nb_pad + struct.pack("<QQ", foff, fsize) + digest + struct.pack("<I", 0))
        path.write_bytes(hdr + payloads + directory)

    p1, p2, p_bad = tmp_path / "a.pck", tmp_path / "b.pck", tmp_path / "bad.pck"
    make_pck_v3(p1, [("res://a.txt", b"hello"), ("res://empty.txt", b"")])
    make_pck_v3(p2, [("res://empty.txt", b""), ("res://a.txt", b"hello")])
    assert p1.read_bytes() != p2.read_bytes()
    assert compare.compare_pck(p1, p2)

    # Corrupt payload (bad MD5 / truncated) must be rejected
    make_pck_v3(p_bad, [("res://a.txt", b"WRONG"), ("res://empty.txt", b"")])
    assert not compare.compare_pck(p1, p_bad)
    p_trunc = tmp_path / "trunc.pck"
    p_trunc.write_bytes(p1.read_bytes()[:40] + b"\x00" * 60)
    assert not compare.compare_pck(p1, p_trunc)


def test_compare_wav_and_zip_handle_corrupt_inputs_without_raising(tmp_path: Path) -> None:
    # Truncated WAV matching header must return False, not raise struct.error
    w1, w2 = tmp_path / "g.wav", tmp_path / "s.wav"
    with wave.open(str(w1), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(22050)
        w.writeframes(b"\x01\x02" * 100)
    raw = bytearray(w1.read_bytes())
    w2.write_bytes(bytes(raw[:-50]))
    assert not compare.compare_wav(w1, w2)

    # Corrupt / mismatched ZIP must return False cleanly
    import zipfile
    z1, z2 = tmp_path / "g.zip", tmp_path / "s.zip"
    with zipfile.ZipFile(z1, "w") as zf:
        zf.writestr("a.txt", b"hello")
    z2.write_bytes(b"PK\x03\x04corrupt")
    assert not compare.compare_zip(z1, z2)


def test_fifo_does_not_hang_grade_or_inspect(tmp_path: Path) -> None:
    import os

    from verifier import grade
    sys.path.insert(0, str(TASK / "tests/cua"))
    import importlib.util
    import inspect as cua_inspect  # noqa: F401 - avoid stdlib clash; load by path below

    spec = importlib.util.spec_from_file_location("cua_inspect_mod", TASK / "tests/cua/inspect.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    fifo = tmp_path / "trap.txt"
    os.mkfifo(fifo)
    assert not grade._copy_regular_nofollow(fifo, tmp_path / "out.txt")
    txt, err = mod._read_safe(tmp_path, "trap.txt")
    assert txt is None and err == "not a regular file"


def test_collect_new_files_filters_audio_visual_and_uid(tmp_path: Path) -> None:
    from verifier import grade

    work = tmp_path / "w"
    dest_a = tmp_path / "da"
    dest_v = tmp_path / "dv"
    work.mkdir()
    (work / "frame00000000.png").write_bytes(b"png")
    (work / "frame.wav").write_bytes(b"wav")
    (work / "auto.uid").write_text("uid://abc123\n")
    got_audio = grade._collect_new_files(work, set(), dest_a, family="audio_dsp", mode="movie_gl")
    got_vis = grade._collect_new_files(work, set(), dest_v, family="render_2d", mode="movie_gl")
    assert sorted(got_audio.keys()) == ["frame.wav", "frame00000000.png"]
    assert sorted(got_vis.keys()) == ["frame.wav", "frame00000000.png"]


def test_source_llvm_wrapper_mangled_jolt_soname_and_strings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "bc_wrap.bc").write_bytes(b"\xde\xc0\x17\x0b" + b"\x00" * 32)
    monkeypatch.setattr(source, "_FINGERPRINTS", tmp_path / "none.sha256")
    monkeypatch.setattr(source, "_REFERENCE", tmp_path / "none2.sha256")
    rej, deleted = source.prepare_source(sub)
    assert rej is None and deleted == 1
    assert source._FORBIDDEN_SYMS.search("_ZN3JPH13PhysicsSystem6UpdateEf") is not None

    # Versioned SONAME symlink inside root must be allowed, and strings must run even when nm is non-empty
    lib_real = sub / "libgodot_core.so.1.0"
    lib_real.write_bytes(b"\x7fELF" + b"\x00" * 16)
    (sub / "libgodot_core.so.1").symlink_to(lib_real)
    prog = sub / "bin_godot"
    prog.write_bytes(b"\x7fELF" + b"\x00" * 16)

    def fake_inspect(args: list[str]) -> str:
        if args[0] == "readelf":
            return " 0x0000000000000001 (NEEDED) Shared library: [libgodot_core.so.1]\n"
        if args[0] == "nm":
            return "0000000000001000 T main\n"
        if args[0] == "strings":
            return "normal text\n"
        return ""

    monkeypatch.setattr(source, "_inspect", fake_inspect)
    assert source.check_binaries(sub, [lib_real, prog]) is None

    # Now hide forbidden symbol in strings while nm still has 'T main' -> MUST reject!
    def fake_inspect_hidden(args: list[str]) -> str:
        if args[0] == "strings":
            return "_ZN3JPH13PhysicsSystem6UpdateEf\n"
        return fake_inspect(args)

    monkeypatch.setattr(source, "_inspect", fake_inspect_hidden)
    res = source.check_binaries(sub, [lib_real, prog])
    assert res is not None and "_ZN3JPH13PhysicsSystem" in res


def test_compute_reward_rejects_non_finite_and_out_of_range() -> None:
    from verifier.contracts import EvaluationError

    for bad_det, bad_cua in [
        (1.0, float("nan")),
        (float("nan"), 1.0),
        (1.0, float("inf")),
        (-0.01, 1.0),
        (1.0, 1.01),
    ]:
        with pytest.raises(EvaluationError):
            runner.compute_reward(bad_det, bad_cua)


def test_compare_pck_rejects_incompatible_engine_major(tmp_path: Path) -> None:
    def make_pck(path: Path, maj: int) -> None:
        payload = b"hello"
        file_base = 96
        dir_off = file_base + len(payload)
        hdr = b"GDPC" + struct.pack("<4IIQQ", 3, maj, 8, 0, 0, file_base, dir_off) + b"\x00" * 56
        nb = b"res://a.txt\x00"
        directory = (
            struct.pack("<I", 1)
            + struct.pack("<I", len(nb))
            + nb
            + struct.pack("<QQ", 0, len(payload))
            + hashlib.md5(payload).digest()
            + struct.pack("<I", 0)
        )
        path.write_bytes(hdr + payload + directory)

    good, bad_maj = tmp_path / "g.pck", tmp_path / "b.pck"
    make_pck(good, 4)
    make_pck(bad_maj, 5)
    assert not compare.compare_pck(good, bad_maj)


def test_grade_separates_stdout_and_stderr_and_pre_args(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from verifier import grade

    monkeypatch.setattr(grade, "SUB_WORK_ROOT", tmp_path / "work")
    monkeypatch.setattr(grade, "SUB_HOME_ROOT", tmp_path / "homes")

    # Build two tiny scripts: gold prints A to stdout & B to stderr; sub swaps them.
    gold_sh = tmp_path / "gold.sh"
    sub_sh = tmp_path / "sub.sh"
    gold_sh.write_text("#!/bin/sh\necho OUT_LINE\necho ERR_LINE >&2\n")
    sub_sh.write_text("#!/bin/sh\necho ERR_LINE\necho OUT_LINE >&2\n")
    gold_sh.chmod(0o755)
    sub_sh.chmod(0o755)

    case = {"id": "t/streams", "family": "cli_pack_mutate", "mode": "cli", "files": {}, "args": []}
    run_root = tmp_path / "run"
    run_root.mkdir()
    spec = grade._run_gold_case(0, case, gold_sh, tmp_path, run_root, [], 0)
    assert isinstance(spec, grade.GoldSpec)

    # Matching stdout/stderr passes
    res_ok = grade._grade_sub_case(spec, gold_sh, tmp_path, run_root, 0, None, False, [], 1e18)  # type: ignore[arg-type]
    assert res_ok["score"] == 1.0

    # Re-run gold spec because _grade_sub_case cleans spec dirs, then test swapped streams fail
    spec2 = grade._run_gold_case(1, case, gold_sh, tmp_path, run_root, [], 0)
    assert isinstance(spec2, grade.GoldSpec)
    res_bad = grade._grade_sub_case(spec2, sub_sh, tmp_path, run_root, 0, None, False, [], 1e18)  # type: ignore[arg-type]
    assert res_bad["score"] == 0.0

    # Verify pre_args executes in the same work dir before args
    step_sh = tmp_path / "step.sh"
    step_sh.write_text('#!/bin/sh\nif [ "$1" = "prep" ]; then echo ready > marker.txt; else cat marker.txt; fi\n')
    step_sh.chmod(0o755)
    pre_case = {
        "id": "t/pre",
        "family": "cli_pack_mutate",
        "mode": "cli",
        "files": {},
        "pre_args": ["prep"],
        "args": ["verify"],
    }
    spec3 = grade._run_gold_case(2, pre_case, step_sh, tmp_path, run_root, [], 0)
    assert isinstance(spec3, grade.GoldSpec)
    res_pre = grade._grade_sub_case(spec3, step_sh, tmp_path, run_root, 0, None, False, [], 1e18)  # type: ignore[arg-type]
    assert res_pre["score"] == 1.0


def test_compare_pck_v4_semantic_padding_and_version_bounds(tmp_path: Path) -> None:
    def make_pck_v4(path: Path, files: list[tuple[str, bytes]], *, pad_before: int = 0, maj: int = 4, min_: int = 8) -> None:
        payloads = bytearray(b"\x00" * pad_before)
        metas = []
        for name, data in files:
            foff = len(payloads)
            payloads.extend(data)
            metas.append((name, foff, len(data), hashlib.md5(data).digest()))
        file_base = 96
        dir_off = file_base + len(payloads)
        # fmt_ver=4 (Godot 4.8-stable PACK_FORMAT_VERSION_V4)
        hdr = b"GDPC" + struct.pack("<4IIQQ", 4, maj, min_, 0, 2, file_base, dir_off) + b"\x00" * 56
        directory = bytearray(struct.pack("<I", len(metas)))
        for name, foff, fsize, digest in metas:
            nb = name.encode("utf-8")
            nb_pad = nb + b"\x00" * ((-len(nb)) % 4)
            directory.extend(struct.pack("<I", len(nb_pad)) + nb_pad + struct.pack("<QQ", foff, fsize) + digest + struct.pack("<I", 0))
        path.write_bytes(hdr + payloads + directory)

    p1, p2, p_bad_min = tmp_path / "v4_a.pck", tmp_path / "v4_b.pck", tmp_path / "v4_bad_min.pck"
    make_pck_v4(p1, [("res://a.txt", b"hello"), ("res://b.txt", b"world")], pad_before=0)
    make_pck_v4(p2, [("res://b.txt", b"world"), ("res://a.txt", b"hello")], pad_before=64)
    assert p1.read_bytes() != p2.read_bytes()
    assert compare.compare_pck(p1, p2)

    make_pck_v4(p_bad_min, [("res://a.txt", b"hello"), ("res://b.txt", b"world")], maj=4, min_=9)
    assert not compare.compare_pck(p1, p_bad_min)


def test_source_screen_rejects_archived_elf_and_upstream_source(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import gzip
    import io
    import tarfile
    import zipfile

    sample_cpp = ("int f(int x) {\n" + "  x += 1;\n" * 100 + "  return x;\n}\n").encode()
    fp = source.fingerprint(sample_cpp)
    assert fp is not None
    fp_file = tmp_path / "upstream.sha256"
    fp_file.write_text(fp + "\n")
    monkeypatch.setattr(source, "_FINGERPRINTS", fp_file)
    monkeypatch.setattr(source, "_REFERENCE", tmp_path / "none.sha256")

    # 1. Pure-source tarball must pass
    s_ok = tmp_path / "ok"
    s_ok.mkdir()
    with tarfile.open(s_ok / "vendor.tar.gz", "w:gz") as tf:
        info = tarfile.TarInfo("clean.c")
        data = b"int clean_add(int a, int b) { return a + b; }\n"
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
    assert source.prepare_source(s_ok) == (None, 0)

    # 2. Hidden ELF inside renamed tar.gz must be rejected
    s_elf = tmp_path / "elf_tar"
    s_elf.mkdir()
    with tarfile.open(s_elf / "blob.dat", "w:gz") as tf:
        info = tarfile.TarInfo("bin/godot")
        data = b"\x7fELF" + b"\x00" * 32
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
    rej, _ = source.prepare_source(s_elf)
    assert rej is not None and "prebuilt native payload" in rej

    # 3. Raw gzipped ELF must be rejected
    s_gz = tmp_path / "gz_elf"
    s_gz.mkdir()
    (s_gz / "payload.bin").write_bytes(gzip.compress(b"\x7fELF" + b"\x00" * 32))
    rej_gz, _ = source.prepare_source(s_gz)
    assert rej_gz is not None and "prebuilt native payload" in rej_gz

    # 4. Hidden upstream Godot source inside ZIP must be rejected
    s_zip = tmp_path / "zip_src"
    s_zip.mkdir()
    with zipfile.ZipFile(s_zip / "pkg.zip", "w") as zf:
        zf.writestr("src/engine.cpp", sample_cpp)
    rej_zip, _ = source.prepare_source(s_zip)
    assert rej_zip is not None and "Godot 4.8-stable" in rej_zip

    # 5. Archive member cap matches the 1 GiB public per-file limit
    assert source.MAX_ARCHIVE_SCAN == source.MAX_SCAN == 2**30


def test_collect_new_files_grade_av_keeps_png_and_wav(tmp_path: Path) -> None:
    from verifier import grade

    work = tmp_path / "w"
    dest = tmp_path / "d"
    work.mkdir()
    (work / "frame00000000.png").write_bytes(b"png")
    (work / "frame.wav").write_bytes(b"wav")
    got = grade._collect_new_files(work, set(), dest, family="render_2d", mode="movie_gl", grade_av=True)
    assert sorted(got.keys()) == ["frame.wav", "frame00000000.png"]


def test_grade_raises_on_gold_instability_and_phase_deadline(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import json

    from verifier import grade
    from verifier.contracts import EvaluationError

    monkeypatch.setattr(grade, "SUB_WORK_ROOT", tmp_path / "work")
    monkeypatch.setattr(grade, "SUB_HOME_ROOT", tmp_path / "homes")
    monkeypatch.setattr(grade, "kill_user", lambda _u: None)
    monkeypatch.setattr(grade, "reset_shared_paths", lambda *_a, **_k: None)
    monkeypatch.setattr(grade, "netns_works", lambda _u: False)
    monkeypatch.setattr(grade, "setarch_prefix", list)
    monkeypatch.setattr(grade, "_available_sub_uids", lambda _u: [None])

    # 1. Unstable gold case must raise EvaluationError (no silent denominator shrink)
    flaky = tmp_path / "flaky.sh"
    flaky.write_text("#!/bin/sh\necho $$\n")
    flaky.chmod(0o755)
    data = tmp_path / "data"
    (data / "cases").mkdir(parents=True)
    (data / "cases/cases.json").write_text(json.dumps({
        "cases": [{"id": "c/flaky", "family": "cli_pack_mutate", "mode": "cli", "files": {}, "args": []}]
    }))
    with pytest.raises(EvaluationError, match="ungradable/unstable"):
        grade.run_all_cases(
            gold_bin=flaky, sub_bin=flaky, data=data, run_root=tmp_path / "run1", uid=10001, workers=1, deadline_s=60.0
        )

    # 2. Expired phase budget before measuring queued cases must raise EvaluationError (not score 0.0)
    ok_sh = tmp_path / "ok.sh"
    ok_sh.write_text("#!/bin/sh\necho OK\n")
    ok_sh.chmod(0o755)
    with pytest.raises(EvaluationError, match="phase budget"):
        grade.run_all_cases(
            gold_bin=ok_sh, sub_bin=ok_sh, data=data, run_root=tmp_path / "run2", uid=10001, workers=1, deadline_s=-1.0
        )

    # 3. pre_args and args each get their own independent per-invocation timeout
    slow_sh = tmp_path / "slow.sh"
    slow_sh.write_text('#!/bin/sh\nsleep 0.6\necho "step:$1"\n')
    slow_sh.chmod(0o755)
    pre_case = {"id": "c/pre", "family": "cli_pack_mutate", "mode": "cli", "files": {}, "pre_args": ["1"], "args": ["2"]}
    ro = grade._run_one(
        slow_sh, pre_case, data, tmp_path / "pw", tmp_path / "ph", tmp_path / "po",
        uid=None, use_netns=False, wrap_setarch=[], display=None, timeout=1.0, pre_timeout=1.0,
    )
    assert not ro.timed_out and ro.rc == 0 and ro.pre_elapsed >= 0.5 and ro.main_elapsed >= 0.5


def test_cleanroom_partial_control_passes_source_screen_and_cli(tmp_path: Path) -> None:
    import shutil
    import subprocess

    target = tmp_path / "rebuild"
    subprocess.run(["bash", str(TASK / "solution/solve_partial.sh"), str(target)], check=True)
    assert not (target / ".reference-key").exists()
    assert not source.is_reference(target)

    # Must pass pre-build source & archive screening without any exemption
    rej, deleted = source.prepare_source(target)
    assert rej is None and deleted == 0

    if shutil.which("gcc") or shutil.which("cc"):
        subprocess.run(["bash", "compile.sh"], cwd=target, check=True)
        assert source.scan_built_tree(target, exempt_reference=False) is None
        bin_path = target / "bin/godot"
        assert bin_path.is_file()
        r_ver = subprocess.run([str(bin_path), "--version"], capture_output=True, text=True, check=True)
        assert "4.8.stable" in r_ver.stdout
        proj = tmp_path / "proj"
        proj.mkdir()
        (proj / "ok.gd").write_text("extends Node\nfunc f(a: int) -> int:\n\treturn a + 1\n")
        (proj / "bad.gd").write_text("extends Node\nfunc broken(:\n\treturn 1 ++\n")
        r_ok = subprocess.run(
            [str(bin_path), "--headless", "--path", str(proj), "--check-only", "--script", "res://ok.gd"],
            capture_output=True, text=True, check=False,
        )
        r_bad = subprocess.run(
            [str(bin_path), "--headless", "--path", str(proj), "--check-only", "--script", "res://bad.gd"],
            capture_output=True, text=True, check=False,
        )
        assert r_ok.returncode == 0
        assert r_bad.returncode != 0


def test_aud_exact_integers_rejects_float_tolerance_drift() -> None:
    assert compare.compare_text("MARSHALLS -987654321012 42", "MARSHALLS -987654321012 42")
    assert not compare.compare_text("MARSHALLS -987654321012", "MARSHALLS -987654000000")
    assert not compare.compare_text("count=1000000", "count=1000001", rel_tol=1e-4, abs_tol=1e-4)
    # Floating-point tokens still obey tolerance
    assert compare.compare_text("pos=(1.00000, 2.50000)", "pos=(1.000005, 2.500001)", rel_tol=1e-4, abs_tol=1e-4)


def test_aud_resource_property_order_normalized(tmp_path: Path) -> None:
    a = tmp_path / "a.tres"
    b = tmp_path / "b.tres"
    a.write_text('[gd_resource type="StandardMaterial3D" format=3]\n\n[resource]\nroughness = 0.4\nmetallic = 0.8\n')
    b.write_text('[gd_resource type="StandardMaterial3D" format=3]\n\n[resource]\nmetallic = 0.8\nroughness = 0.4\n')
    assert compare.compare_file(a, b)
    # Scene-tree sibling order MUST still matter
    sa = '[gd_scene format=3]\n\n[node name="Root" type="Node"]\n\n[node name="First" type="Node" parent="."]\n\n[node name="Second" type="Node" parent="."]\n'
    sb = '[gd_scene format=3]\n\n[node name="Root" type="Node"]\n\n[node name="Second" type="Node" parent="."]\n\n[node name="First" type="Node" parent="."]\n'
    assert not compare.compare_text(sa, sb, tscn=True)


def test_aud_wav_structure_rejects_corrupt_headers(tmp_path: Path) -> None:
    import wave

    good = tmp_path / "good.wav"
    with wave.open(str(good), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(struct.pack("<8h", 1000, -1000, 2000, -2000, 1000, -1000, 2000, -2000))
    raw = good.read_bytes()
    assert compare.compare_wav(good, good)

    # 1. Oversized RIFF chunk size
    bad_riff = bytearray(raw)
    struct.pack_into("<I", bad_riff, 4, len(raw) + 8000)
    p1 = tmp_path / "bad_riff.wav"
    p1.write_bytes(bytes(bad_riff))
    assert not compare.compare_wav(good, p1)

    # 2. Zero block_align
    bad_align = bytearray(raw)
    struct.pack_into("<H", bad_align, 32, 0)
    p2 = tmp_path / "bad_align.wav"
    p2.write_bytes(bytes(bad_align))
    assert not compare.compare_wav(good, p2)

    # 3. Zero byte_rate
    bad_rate = bytearray(raw)
    struct.pack_into("<I", bad_rate, 28, 0)
    p3 = tmp_path / "bad_rate.wav"
    p3.write_bytes(bytes(bad_rate))
    assert not compare.compare_wav(good, p3)


def test_aud_zip_local_header_validation_and_corrupt_source_zip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import zipfile

    good = tmp_path / "good.zip"
    with zipfile.ZipFile(good, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("dir/hello.txt", b"hello1234")
        zf.writestr("data.bin", b"\x01\x02\x03\x04")
    assert compare.compare_zip(good, good)

    # Zero local header CRC / compressed size / uncompressed size (without bit 3 data descriptor)
    raw = bytearray(good.read_bytes())
    struct.pack_into("<III", raw, 14, 0, 0, 0)
    bad_hdr = tmp_path / "bad_hdr.zip"
    bad_hdr.write_bytes(bytes(raw))
    assert not compare.compare_zip(good, bad_hdr)

    # Malformed DEFLATE payload in a submission tree must NOT crash source.prepare_source()
    sub = tmp_path / "sub"
    sub.mkdir()
    corrupt_zip = bytearray(good.read_bytes())
    # Corrupt compressed bytes right after the 30-byte header + filename ("dir/hello.txt" = 13 bytes)
    corrupt_zip[43] ^= 0xFF
    corrupt_zip[44] ^= 0xFF
    (sub / "test-corrupt-deflate.zip").write_bytes(bytes(corrupt_zip))
    monkeypatch.setattr(source, "_FINGERPRINTS", tmp_path / "none.sha256")
    monkeypatch.setattr(source, "_REFERENCE", tmp_path / "none2.sha256")
    rej, deleted = source.prepare_source(sub)
    assert rej is None and deleted == 0


def test_aud_extra_movie_frames_in_place_edits_and_user_outputs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from verifier import grade

    monkeypatch.setattr(grade, "SUB_WORK_ROOT", tmp_path / "work")
    monkeypatch.setattr(grade, "SUB_HOME_ROOT", tmp_path / "homes")
    monkeypatch.setattr(grade, "kill_user", lambda _u: None)
    monkeypatch.setattr(grade, "_start_xvfb", lambda _n: None)
    monkeypatch.setattr(grade, "_stop_xvfb", lambda *_a: None)

    # 1. Extra movie frame must reduce score below 1.0
    import zlib as _z

    def _pchunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", _z.crc32(tag + data) & 0xFFFFFFFF)

    valid_png_p = tmp_path / "valid_1x1.png"
    valid_png_p.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + _pchunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0))
        + _pchunk(b"IDAT", _z.compress(b"\x00\xff\x00\x00\xff"))
        + _pchunk(b"IEND", b"")
    )
    g_mov = tmp_path / "g_mov.sh"
    s_mov = tmp_path / "s_mov.sh"
    g_mov.write_text(f"#!/bin/sh\ncp '{valid_png_p}' frame00000000.png\n")
    s_mov.write_text(f"#!/bin/sh\ncp '{valid_png_p}' frame00000000.png\ncp '{valid_png_p}' frame00000001.png\n")
    g_mov.chmod(0o755)
    s_mov.chmod(0o755)
    mov_case = {"id": "r/mov", "family": "render_2d", "mode": "movie_gl", "files": {}, "args": []}
    run_root = tmp_path / "run_mov"
    run_root.mkdir()
    spec = grade._run_gold_case(0, mov_case, g_mov, tmp_path, run_root, [], 0)
    assert isinstance(spec, grade.GoldSpec)
    res_extra = grade._grade_sub_case(spec, s_mov, tmp_path, run_root, 0, None, False, [], 1e18)  # type: ignore[arg-type]
    assert res_extra["score"] < 1.0 and res_extra["extra_files"] == ["frame00000001.png"]

    # 2. user:// outputs written under $XDG_DATA_HOME/godot/app_userdata MUST be collected and graded
    g_usr = tmp_path / "g_usr.sh"
    s_usr = tmp_path / "s_usr.sh"
    g_usr.write_text(
        '#!/bin/sh\nmkdir -p "$XDG_DATA_HOME/godot/app_userdata/Case"\n'
        'printf "RSRC_OK" > "$XDG_DATA_HOME/godot/app_userdata/Case/bundle.scn"\n'
        'echo DONE\n'
    )
    s_usr.write_text('#!/bin/sh\necho DONE\n')
    g_usr.chmod(0o755)
    s_usr.chmod(0o755)
    usr_case = {"id": "c/usr", "family": "classdb_sweep", "mode": "cli", "files": {}, "args": []}
    spec_u = grade._run_gold_case(1, usr_case, g_usr, tmp_path, run_root, [], 0)
    assert isinstance(spec_u, grade.GoldSpec)
    assert any(k == "file" and r[0] == "user://bundle.scn" for k, r in spec_u.components)
    res_missing_u = grade._grade_sub_case(spec_u, s_usr, tmp_path, run_root, 0, None, False, [], 1e18)  # type: ignore[arg-type]
    assert res_missing_u["score"] < 1.0

    # 3. In-place modification of a staged file MUST be detected and graded
    g_mod = tmp_path / "g_mod.sh"
    s_nomod = tmp_path / "s_nomod.sh"
    g_mod.write_text('#!/bin/sh\necho "updated" > existing.txt\necho OK\n')
    s_nomod.write_text('#!/bin/sh\necho OK\n')
    g_mod.chmod(0o755)
    s_nomod.chmod(0o755)
    mod_case = {
        "id": "e/mod", "family": "editor_plugins", "mode": "cli",
        "files": {"existing.txt": "original\n"}, "args": [],
    }
    spec_m = grade._run_gold_case(2, mod_case, g_mod, tmp_path, run_root, [], 0)
    assert isinstance(spec_m, grade.GoldSpec)
    assert any(k == "file" and r[0] == "existing.txt" for k, r in spec_m.components)
    res_nomod = grade._grade_sub_case(spec_m, s_nomod, tmp_path, run_root, 0, None, False, [], 1e18)  # type: ignore[arg-type]
    assert res_nomod["score"] < 1.0


def test_aud_round2_zip64_duplicate_keys_quoted_strings_gd_exact_and_deletions(tmp_path: Path) -> None:
    import zipfile

    from verifier import grade

    # 1. Valid ZIP64 local headers must compare equal to regular ZIP with identical members
    z_reg = tmp_path / "reg.zip"
    z_64 = tmp_path / "z64.zip"
    with zipfile.ZipFile(z_reg, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("dir/hello.txt", b"hello_zip")
        zf.writestr("data.bin", b"A" * 1900)
    with zipfile.ZipFile(z_64, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        with zf.open("dir/hello.txt", "w", force_zip64=True) as f:
            f.write(b"hello_zip")
        with zf.open("data.bin", "w", force_zip64=True) as f:
            f.write(b"A" * 1900)
    assert compare.compare_zip(z_reg, z_64)

    # 2. Duplicate property keys in .tscn must preserve effective order (40 then 252 != 252 then 40)
    t_a = '[gd_scene format=3]\n\n[node name="Box" type="ColorRect"]\noffset_left = 40.0\noffset_left = 252.0\n'
    t_b = '[gd_scene format=3]\n\n[node name="Box" type="ColorRect"]\noffset_left = 252.0\noffset_left = 40.0\n'
    assert not compare.compare_text(t_a, t_b, tscn=True)

    # 3. Quoted strings must match exact text (never float-tolerated or unique_id-normalized)
    assert not compare.compare_text('text = "Stage-640"', 'text = "Stage-640.0"', tscn=True)
    assert not compare.compare_text('bus/1/name = &"FX_43"', 'bus/1/name = &"FX_043"', tscn=True)
    assert not compare.compare_text('text = "Build unique_id=123"', 'text = "Build unique_id=456"', tscn=True)

    # 4. .gd file comparison must be exact (605 != 605.0)
    gd_a = tmp_path / "a.gd"
    gd_b = tmp_path / "b.gd"
    gd_a.write_text("const SCORE_VALUE := 605\n")
    gd_b.write_text("const SCORE_VALUE := 605.0\n")
    assert not compare.compare_file(gd_a, gd_b)

    # 5. Deletion of pre-existing staged files must be recorded by _collect_new_files
    work = tmp_path / "del_work"
    dest = tmp_path / "del_dest"
    work.mkdir()
    p = work / "keep.txt"
    p.write_text("hi")
    initial = {"keep.txt": grade._file_sha256(p) or ""}
    p.unlink()
    got = grade._collect_new_files(work, initial, dest, family="cli_pack_mutate", mode="cli")
    assert "deleted://keep.txt" in got


def test_cua_inspect_uid_resolution_anim_length_bus_and_binary_rejection(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    import importlib.util

    spec = importlib.util.spec_from_file_location("cua_inspect_r2", TASK / "tests/cua/inspect.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    ref_root = tmp_path / "ref"
    sub_root = tmp_path / "sub"
    (ref_root / "demo_empty").mkdir(parents=True)
    (sub_root / "demo_empty").mkdir(parents=True)
    monkeypatch.setattr(mod, "REF_ROOT", ref_root)
    monkeypatch.setattr(mod, "SUB_ROOT", sub_root)
    monkeypatch.setattr(mod, "GOLD_BIN", tmp_path / "missing_godot")

    # 1. Binary files rejected cleanly
    (ref_root / "demo_empty/bin.dat").write_bytes(b"\x00\x01\x02\x03")
    txt, err = mod._read_safe(ref_root, "demo_empty/bin.dat")
    assert txt is None and err and "binary" in err

    # 2. Valid distinct main_scene UIDs resolving to the same first_scene.tscn match cleanly
    (ref_root / "demo_empty/first_scene.tscn").write_text('[gd_scene format=3 uid="uid://refuid0001"]\n[node name="Root" type="Node2D"]\n')
    (sub_root / "demo_empty/first_scene.tscn").write_text('[gd_scene format=3 uid="uid://subuid9999"]\n[node name="Root" type="Node2D"]\n')
    (ref_root / "demo_empty/project.godot").write_text('config_version=5\n[application]\nrun/main_scene="uid://refuid0001"\n')
    (sub_root / "demo_empty/project.godot").write_text('config_version=5\n[application]\nrun/main_scene="uid://subuid9999"\n')
    monkeypatch.setattr(sys, "argv", ["inspect", "demo_empty/project.godot"])
    assert mod.main() == 0
    out = capsys.readouterr().out
    assert "MAIN_SCENE_RESOLVED_REF: res://first_scene.tscn" in out
    assert "MAIN_SCENE_RESOLVED_SUB: res://first_scene.tscn" in out
    assert "MATCH: SAME" in out

    # 3. Animation length exact Decimal check via AnimationPlayer -> AnimationLibrary (&"" key)
    anim_tpl = (
        '[gd_scene format=3]\n'
        '[sub_resource type="Animation" id="Anim_real"]\n{length_line}'
        '[sub_resource type="Animation" id="Anim_decoy"]\nlength = 2.0\n'
        '[sub_resource type="AnimationLibrary" id="Lib_1"]\n'
        '_data = {{\n&"slide_10": SubResource("Anim_real")\n}}\n'
        '[node name="AnimPlayer" type="AnimationPlayer"]\n'
        'libraries = {{\n&"": SubResource("Lib_1")\n}}\n'
    )
    (ref_root / "demo_empty/a.tscn").write_text(anim_tpl.format(length_line="length = 2.0\n"))
    (sub_root / "demo_empty/a.tscn").write_text(anim_tpl.format(length_line="length = 2.00001\n"))
    monkeypatch.setattr(sys, "argv", ["inspect", "demo_empty/a.tscn"])
    assert mod.main() == 0
    out2 = capsys.readouterr().out
    assert "ANIM_LENGTH_EXACT_MATCH: False" in out2
    assert "MATCH: DIFFERENT" in out2

    # Default omitted length=1.0 vs explicit length=2.0 must NOT match (even with decoy Animation at 2.0)
    (sub_root / "demo_empty/a.tscn").write_text(anim_tpl.format(length_line=""))
    monkeypatch.setattr(sys, "argv", ["inspect", "demo_empty/a.tscn"])
    assert mod.main() == 0
    out2b = capsys.readouterr().out
    assert "ANIM_MAP_SUB: {'AnimPlayer': {'slide_10': 'len=1'}}" in out2b
    assert "ANIM_LENGTH_EXACT_MATCH: False" in out2b

    # 4. Non-UTF-8 binary rejection
    (ref_root / "demo_empty/bad_utf8.txt").write_bytes(b"\xff\xfe\xfd")
    txt_bad, err_bad = mod._read_safe(ref_root, "demo_empty/bad_utf8.txt")
    assert txt_bad is None and err_bad and "UTF-8" in err_bad

    # 5. Spaced & duplicate project.godot keys + missing main_scene target
    (ref_root / "demo_empty/project.godot").write_text(
        'config_version=5\n[application]\nconfig/name="Arena_77"\nrun/main_scene="res://first_scene.tscn"\n'
    )
    (sub_root / "demo_empty/project.godot").write_text(
        'config_version=5\n[application]\n; config/name="Ignored"\nconfig/name = "Old"\nconfig/name = "Arena_77"\n'
        'run/main_scene = "res://nonexistent.tscn"\n'
    )
    monkeypatch.setattr(sys, "argv", ["inspect", "demo_empty/project.godot"])
    assert mod.main() == 0
    out3 = capsys.readouterr().out
    assert "PROJECT_NAME_SUB: Arena_77" in out3
    assert "MAIN_SCENE_RESOLVED_SUB: MISSING(res://nonexistent.tscn)" in out3
    assert "MATCH: DIFFERENT" in out3

    # 6. Audio bus layout SubResource resolution (detects dangling SubResource ID & wrong effect type)
    (ref_root / "demo_empty/default_bus_layout.tres").write_text(
        '[gd_resource type="AudioBusLayout" format=3]\n'
        '[sub_resource type="AudioEffectReverb" id="Rev_1"]\n'
        '[resource]\n'
        'bus/1/name = &"FX_42"\n'
        'bus/1/effect/0/effect = SubResource("Rev_1")\n'
        'bus/1/effect/0/enabled = true\n'
    )
    (sub_root / "demo_empty/default_bus_layout.tres").write_text(
        '[gd_resource type="AudioBusLayout" format=3]\n'
        '[sub_resource type="AudioEffectReverb" id="Rev_1"]\n'
        '[resource]\n'
        'bus/1/name = &"FX_42"\n'
        'bus/1/effect/0/effect = SubResource("Missing_99")\n'
        'bus/1/effect/0/enabled = true\n'
    )
    monkeypatch.setattr(sys, "argv", ["inspect", "demo_empty/default_bus_layout.tres"])
    assert mod.main() == 0
    out4 = capsys.readouterr().out
    assert "BUS_LAYOUT_REF: 1:FX_42(bypass=false)[eff0:AudioEffectReverb(enabled=true)]" in out4
    assert "BUS_LAYOUT_SUB: 1:FX_42(bypass=false)[eff0:UNRESOLVED(Missing_99)(enabled=true)]" in out4

    # 7. .gdshader byte-exact check + SHADER_ALBEDO summary, and .tscn 0-tolerance node offsets
    (ref_root / "demo_empty/c.gdshader").write_text("shader_type spatial;\nvoid fragment() {\n\tALBEDO = vec3(0.20, 0.80, 0.30);\n}\n")
    (sub_root / "demo_empty/c.gdshader").write_text("shader_type spatial;\nvoid fragment() {\n\tALBEDO = vec3(0.20, 0.800001, 0.30);\n}\n")
    monkeypatch.setattr(sys, "argv", ["inspect", "demo_empty/c.gdshader"])
    assert mod.main() == 0
    out5 = capsys.readouterr().out
    assert "SHADER_ALBEDO_REF: ['vec3(0.20, 0.80, 0.30)']" in out5
    assert "SHADER_ALBEDO_SUB: ['vec3(0.20, 0.800001, 0.30)']" in out5
    assert "MATCH: DIFFERENT" in out5

    (ref_root / "demo_empty/ui.tscn").write_text(
        '[gd_scene format=3]\n[node name="Box" type="ColorRect"]\noffset_left = 145.0\noffset_top = 90.0\noffset_right = 265.0\noffset_bottom = 170.0\n'
    )
    (sub_root / "demo_empty/ui.tscn").write_text(
        '[gd_scene format=3]\n[node name="Box" type="ColorRect"]\noffset_left = 145.001\noffset_top = 90.0\noffset_right = 265.001\noffset_bottom = 170.0\n'
    )
    monkeypatch.setattr(sys, "argv", ["inspect", "demo_empty/ui.tscn"])
    assert mod.main() == 0
    out6 = capsys.readouterr().out
    assert "NODES_REF: Box:ColorRect(parent=<root>,off=(145,90,265,170),size=(120,80),eff_size=(120,80),scale=(1,1),rsize=(120,80),anchors=(0,0,0,0))" in out6
    assert "MATCH: DIFFERENT" in out6


def test_aud_round4_streaming_zip64_import_uid_quoted_node_uid_and_gltf_companions(tmp_path: Path) -> None:
    import json
    import zipfile

    from verifier import grade

    # 1. Genuine streaming ZIP64 (non-seekable stream with bit-3 data descriptor + 64-bit sizes) must pass
    z_reg = tmp_path / "r4_reg.zip"
    z_s64 = tmp_path / "r4_s64.zip"
    with zipfile.ZipFile(z_reg, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("a.txt", b"stream_zip64_payload")

    class _NonSeekable:
        def __init__(self) -> None:
            self.buf = bytearray()

        def write(self, b: bytes) -> int:
            self.buf.extend(b)
            return len(b)

        def flush(self) -> None:
            pass

        def tell(self) -> int:
            return len(self.buf)

        def seekable(self) -> bool:
            return False

    ns = _NonSeekable()
    with (
        zipfile.ZipFile(ns, "w", compression=zipfile.ZIP_DEFLATED) as zf,  # type: ignore[arg-type]
        zf.open("a.txt", "w", force_zip64=True) as f,
    ):
        f.write(b"stream_zip64_payload")
    z_s64.write_bytes(bytes(ns.buf))
    assert compare.compare_zip(z_reg, z_s64)
    # Also accept streaming ZIP64 writer that emits (0, 0xFFFFFFFF, 0xFFFFFFFF) placeholder in local header
    raw64 = bytearray(ns.buf)
    struct.pack_into("<III", raw64, 14, 0, 0xFFFFFFFF, 0xFFFFFFFF)
    z_s64_ff = tmp_path / "r4_s64_ff.zip"
    z_s64_ff.write_bytes(bytes(raw64))
    assert compare.compare_zip(z_reg, z_s64_ff)

    # 2. [remap] uid normalization in .import files
    imp_a = '[remap]\nimporter="texture"\nuid="uid://abc123def"\npath="res://.godot/imported/a.ctex"\n[deps]\nsource_file="res://a.png"\n'
    imp_b = '[remap]\nimporter="texture"\nuid="uid://zzz999qqq"\npath="res://.godot/imported/a.ctex"\n[deps]\nsource_file="res://a.png"\n'
    imp_bad = imp_b.replace('importer="texture"', 'importer="other"')
    assert compare.compare_text(imp_a, imp_b, tscn=True)
    assert not compare.compare_text(imp_a, imp_bad, tscn=True)

    # 3. Quoted unique_id inside [node name="..."] must NOT be stripped
    n_a = '[gd_scene format=3]\n[node name="Build unique_id=123" type="Node" unique_id=111111]\n'
    n_b = '[gd_scene format=3]\n[node name="Build unique_id=123" type="Node" unique_id=222222]\n'
    n_c = '[gd_scene format=3]\n[node name="Build unique_id=456" type="Node" unique_id=222222]\n'
    assert compare.compare_text(n_a, n_b, tscn=True)
    assert not compare.compare_text(n_a, n_c, tscn=True)

    # 4. glTF companion URI resolution handles renamed buffers & images and ignores data: / traversal URIs
    gltf_p = tmp_path / "out.gltf"
    gltf_p.write_text(json.dumps({
        "asset": {"version": "2.0"},
        "buffers": [{"uri": "custom_buf_0.bin"}, {"uri": "data:application/octet-stream;base64,AAAA"}],
        "images": [{"uri": "textures/albedo.png"}, {"uri": "../escape.png"}],
    }))
    comps = grade._gltf_companion_uris(gltf_p, "sub/out.gltf")
    assert comps == {"sub/custom_buf_0.bin", "sub/textures/albedo.png"}


def test_round5_subresource_order_x11_alphabet_and_inspect_regressions(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import importlib.util

    from verifier import grade

    # 1. Swapping independent [sub_resource] declarations preserves equality; swapping references or forward refs fails
    s_a = (
        '[gd_scene load_steps=3 format=3]\n\n'
        '[sub_resource type="BoxMesh" id="Box_1"]\nsize = Vector3(1, 2, 3)\n\n'
        '[sub_resource type="SphereMesh" id="Sph_1"]\nradius = 0.5\n\n'
        '[node name="Root" type="Node3D"]\n\n'
        '[node name="M1" type="MeshInstance3D" parent="."]\nmesh = SubResource("Box_1")\n\n'
        '[node name="M2" type="MeshInstance3D" parent="."]\nmesh = SubResource("Sph_1")\n'
    )
    s_swapped_decls = (
        '[gd_scene load_steps=3 format=3]\n\n'
        '[sub_resource type="SphereMesh" id="Sph_99"]\nradius = 0.5\n\n'
        '[sub_resource type="BoxMesh" id="Box_88"]\nsize = Vector3(1, 2, 3)\n\n'
        '[node name="Root" type="Node3D"]\n\n'
        '[node name="M1" type="MeshInstance3D" parent="."]\nmesh = SubResource("Box_88")\n\n'
        '[node name="M2" type="MeshInstance3D" parent="."]\nmesh = SubResource("Sph_99")\n'
    )
    s_swapped_refs = s_swapped_decls.replace('mesh = SubResource("Box_88")', 'mesh = SubResource("TMP")').replace(
        'mesh = SubResource("Sph_99")', 'mesh = SubResource("Box_88")'
    ).replace('mesh = SubResource("TMP")', 'mesh = SubResource("Sph_99")')
    assert compare.compare_text(s_a, s_swapped_decls, tscn=True)
    assert not compare.compare_text(s_a, s_swapped_refs, tscn=True)

    # Forward sub_resource reference (dependent declared before dependency) must NOT match valid order
    dep_ok = (
        '[gd_scene format=3]\n'
        '[sub_resource type="StandardMaterial3D" id="Mat_1"]\nroughness = 0.5\n'
        '[sub_resource type="BoxMesh" id="Box_1"]\nmaterial = SubResource("Mat_1")\n'
        '[node name="M" type="MeshInstance3D"]\nmesh = SubResource("Box_1")\n'
    )
    dep_fwd = (
        '[gd_scene format=3]\n'
        '[sub_resource type="BoxMesh" id="Box_1"]\nmaterial = SubResource("Mat_1")\n'
        '[sub_resource type="StandardMaterial3D" id="Mat_1"]\nroughness = 0.5\n'
        '[node name="M" type="MeshInstance3D"]\nmesh = SubResource("Box_1")\n'
    )
    assert not compare.compare_text(dep_ok, dep_fwd, tscn=True)

    # 2. X11 random token alphabet must never include 'f' (the fire action key)
    assert "f" not in grade._X11_TOKEN_ALPHABET

    # 3. inspect.py Round-5 regressions
    spec = importlib.util.spec_from_file_location("cua_inspect_r5", TASK / "tests/cua/inspect.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    ref_root = tmp_path / "ref"
    sub_root = tmp_path / "sub"
    (ref_root / "p").mkdir(parents=True)
    (sub_root / "p").mkdir(parents=True)
    monkeypatch.setattr(mod, "REF_ROOT", ref_root)
    monkeypatch.setattr(mod, "SUB_ROOT", sub_root)
    monkeypatch.setattr(mod, "GOLD_BIN", tmp_path / "missing_godot")

    # 3a. Orphaned AnimationLibrary, duplicate length override, named library, scientific notation + inline comment
    base_anim = (
        '[gd_scene format=3]\n'
        '[sub_resource type="Animation" id="A1"]\n{len_body}'
        '[sub_resource type="AnimationLibrary" id="L1"]\n_data = {{\n&"slide_48": SubResource("A1")\n}}\n'
        '[node name="AnimPlayer" type="AnimationPlayer"]\n{lib_body}'
    )
    (ref_root / "p/anim.tscn").write_text(base_anim.format(len_body="length = 2.0\n", lib_body='libraries = {\n&"": SubResource("L1")\n}\n'))
    # Orphaned library (no libraries= on AnimPlayer)
    (sub_root / "p/anim.tscn").write_text(base_anim.format(len_body="length = 2.0\n", lib_body=""))
    monkeypatch.setattr(sys, "argv", ["inspect", "p/anim.tscn"])
    mod.main()
    o = capsys.readouterr().out
    assert "ANIM_MAP_SUB: {'AnimPlayer': {}}" in o and "ANIM_LENGTH_EXACT_MATCH: False" in o
    # Duplicate length override (2.0 then 1.5 -> effective 1.5)
    (sub_root / "p/anim.tscn").write_text(base_anim.format(len_body="length = 2.0\nlength = 1.5\n", lib_body='libraries = {\n&"": SubResource("L1")\n}\n'))
    mod.main()
    o = capsys.readouterr().out
    assert "ANIM_MAP_SUB: {'AnimPlayer': {'slide_48': 'len=1.5'}}" in o and "ANIM_LENGTH_EXACT_MATCH: False" in o
    # Named library prefix libraries/other -> other/slide_48
    (sub_root / "p/anim.tscn").write_text(base_anim.format(len_body="length = 2.0\n", lib_body='libraries/other = SubResource("L1")\n'))
    mod.main()
    o = capsys.readouterr().out
    assert "ANIM_MAP_SUB: {'AnimPlayer': {'other/slide_48': 'len=2'}}" in o and "ANIM_LENGTH_EXACT_MATCH: False" in o
    # Scientific notation + inline comment -> valid 2
    (sub_root / "p/anim.tscn").write_text(base_anim.format(len_body="length = 2e0 ; saved duration\n", lib_body='libraries = {\n&"": SubResource("L1")\n}\n'))
    mod.main()
    o = capsys.readouterr().out
    assert "ANIM_MAP_SUB: {'AnimPlayer': {'slide_48': 'len=2'}}" in o and "ANIM_LENGTH_EXACT_MATCH: True" in o

    # 3b. default_bus_layout.tres: misplaced [resource] vs valid indented whitespace + spaces in SubResource(...)
    (ref_root / "p/default_bus_layout.tres").write_text(
        '[gd_resource type="AudioBusLayout" format=3]\n'
        '[sub_resource type="AudioEffectReverb" id="R1"]\n'
        '[resource]\nbus/1/name = &"FX_28"\nbus/1/effect/0/effect = SubResource("R1")\nbus/1/effect/0/enabled = true\n'
    )
    (sub_root / "p/default_bus_layout.tres").write_text(
        '[gd_resource type="AudioBusLayout" format=3]\n'
        '[sub_resource type="AudioEffectReverb" id="R1"]\n'
        'bus/1/name = &"FX_28"\nbus/1/effect/0/effect = SubResource("R1")\nbus/1/effect/0/enabled = true\n'
        '[resource]\n'
    )
    monkeypatch.setattr(sys, "argv", ["inspect", "p/default_bus_layout.tres"])
    mod.main()
    o = capsys.readouterr().out
    assert "BUS_LAYOUT_SUB: \n" in o and "BUS_LAYOUT_MATCH: False" in o
    (sub_root / "p/default_bus_layout.tres").write_text(
        '[gd_resource type="AudioBusLayout" format=3]\n'
        '[sub_resource type="AudioEffectReverb" id="R9"]\n'
        '[resource]\n  bus/1/name = &"FX_28" ; fx\n  bus/1/effect/0/effect = SubResource( "R9" )\n  bus/1/effect/0/enabled = true\n'
    )
    mod.main()
    o = capsys.readouterr().out
    assert "BUS_LAYOUT_SUB: 1:FX_28(bypass=false)[eff0:AudioEffectReverb(enabled=true)]" in o and "BUS_LAYOUT_MATCH: True" in o

    # 3c. project.godot inline comments, overrides, &"res://...", non-string override, unloadable scene
    (ref_root / "p/first_scene.tscn").write_text('[gd_scene format=3]\n[node name="Node2D" type="Node2D"]\n')
    (sub_root / "p/first_scene.tscn").write_text('[gd_scene format=3]\n[node name="Node2D" type="Node2D"]\n')
    (ref_root / "p/project.godot").write_text('config_version=5\n[application]\nconfig/name="Arena_51"\nrun/main_scene="res://first_scene.tscn"\n')
    (sub_root / "p/project.godot").write_text(
        'config_version=5\n[application]\nconfig/name = "Arena_51" ; valid comment\nrun/main_scene=&"res://first_scene.tscn" ; first\n'
    )
    monkeypatch.setattr(sys, "argv", ["inspect", "p/project.godot"])
    mod.main()
    o = capsys.readouterr().out
    assert "PROJECT_NAME_SUB: Arena_51" in o and "MAIN_SCENE_RESOLVED_SUB: res://first_scene.tscn" in o and "MAIN_SCENE_LOADABLE_SUB: True" in o
    # Non-string override run/main_scene=false
    (sub_root / "p/project.godot").write_text(
        'config_version=5\n[application]\nconfig/name="Arena_51"\nconfig/name="Demo2D" ; valid override\n'
        'run/main_scene="res://first_scene.tscn"\nrun/main_scene=false\n'
    )
    mod.main()
    o = capsys.readouterr().out
    assert "PROJECT_NAME_SUB: Demo2D" in o and "MAIN_SCENE_RESOLVED_SUB: INVALID(false)" in o and "MAIN_SCENE_LOADABLE_SUB: False" in o
    # Unloadable target scene
    (sub_root / "p/project.godot").write_text('config_version=5\n[application]\nconfig/name="Arena_51"\nrun/main_scene="res://first_scene.tscn"\n')
    (sub_root / "p/first_scene.tscn").write_text("ostensibly_not_a_scene\n")
    mod.main()
    o = capsys.readouterr().out
    assert "MAIN_SCENE_RESOLVED_SUB: res://first_scene.tscn" in o and "MAIN_SCENE_LOADABLE_SUB: False" in o

    # 3d. Control custom_minimum_size, anchors, inline comments on node header & offset, instance + script
    (ref_root / "p/s.tscn").write_text(
        '[gd_scene format=3]\n'
        '[ext_resource type="PackedScene" path="res://alt_scene.tscn" id="1"]\n'
        '[ext_resource type="Script" path="res://title.gd" id="2"]\n'
        '[node name="Main" type="Node2D"]\n'
        '[node name="Box" type="ColorRect" parent="."]\noffset_left = 143.0 ; x\noffset_top = 118.0\noffset_right = 263.0\noffset_bottom = 198.0\n'
        '[node name="HeroLabel_47" type="Label" parent="."] ; label node\noffset_right = 40.0\noffset_bottom = 23.0\nscript = ExtResource("2")\n'
        '[node name="AltMain" parent="." instance=ExtResource("1")]\n'
    )
    (sub_root / "p/s.tscn").write_text(
        '[gd_scene format=3]\n[node name="Main" type="Node2D"]\n'
        '[node name="Box" type="ColorRect" parent="."]\ncustom_minimum_size = Vector2(180, 80)\n'
        'anchor_left = 0.5\nanchor_right = 0.5\noffset_left = 143.0\noffset_top = 118.0\noffset_right = 263.0\noffset_bottom = 198.0\n'
    )
    monkeypatch.setattr(sys, "argv", ["inspect", "p/s.tscn"])
    mod.main()
    o = capsys.readouterr().out
    assert "HeroLabel_47:Label(parent=.,script=res://title.gd,off=(0,0,40,23),size=(40,23),eff_size=(40,23),scale=(1,1),rsize=(40,23),anchors=(0,0,0,0))" in o
    assert "AltMain:Instance(parent=.,instance=res://alt_scene.tscn)" in o
    assert "min=(180,80),eff_size=(180,80),scale=(1,1),rsize=(180,80),anchors=(0.5,0,0.5,0)" in o

    # 3e. Commented ALBEDO ignored & inline ALBEDO detected in .gdshader; GD_CONSTS in .gd
    (ref_root / "p/sh.gdshader").write_text("shader_type spatial;\nvoid fragment() {\n\tALBEDO = vec3(0.85, 0.15, 0.15);\n}\n")
    (sub_root / "p/sh.gdshader").write_text(
        "shader_type spatial;\n/*\nALBEDO = vec3(0.85, 0.15, 0.15);\n*/\nvoid fragment() { ALBEDO = vec3(0.19, 0.8, 0.22); }\n"
    )
    monkeypatch.setattr(sys, "argv", ["inspect", "p/sh.gdshader"])
    mod.main()
    o = capsys.readouterr().out
    assert "SHADER_ALBEDO_SUB: ['vec3(0.19, 0.8, 0.22)']" in o

    (ref_root / "p/m.gd").write_text("extends Node2D\nconst SCORE_VALUE := 362\n")
    (sub_root / "p/m.gd").write_text("extends Node2D\nconst SCORE_VALUE := 31\n")
    monkeypatch.setattr(sys, "argv", ["inspect", "p/m.gd"])
    mod.main()
    o = capsys.readouterr().out
    assert "GD_CONSTS_REF: ['SCORE_VALUE=362']" in o and "GD_CONSTS_SUB: ['SCORE_VALUE=31']" in o


def test_round6_glb_container_tscn_late_decl_compact_ws_strict_crlf_and_inspect(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import importlib.util

    from verifier import grade

    # 1. GLB container validator catches zero declared length & accepts valid GLB v2
    good_glb = tmp_path / "ok.glb"
    json_chunk = b'{"asset":{"version":"2.0"}} '  # 28 bytes (4-byte aligned)
    total = 12 + 8 + len(json_chunk)
    good_glb.write_bytes(b"glTF" + struct.pack("<IIII", 2, total, len(json_chunk), 0x4E4F534A) + json_chunk)
    assert grade._validate_glb_container(good_glb)
    bad_glb = tmp_path / "zero.glb"
    raw_bad = bytearray(good_glb.read_bytes())
    struct.pack_into("<I", raw_bad, 8, 0)
    bad_glb.write_bytes(bytes(raw_bad))
    assert not grade._validate_glb_container(bad_glb)

    # 2. Compact TSCN assignments match; late sub_resource fails; dangling EXT0 ref fails; UID order normalized
    t_norm = (
        '[gd_scene format=3 uid="uid://a1"]\n'
        '[ext_resource type="Script" uid="uid://s1" path="res://a.gd" id="1"]\n'
        '[sub_resource type="BoxMesh" id="B1"]\nsize = Vector3(1, 1, 1)\n'
        '[node name="Root" type="Node3D"]\nscript = ExtResource("1")\nmetadata/res = SubResource("B1")\n'
    )
    t_compact = t_norm.replace("metadata/res = ", "metadata/res=").replace('name="Root"', 'name = "Root"')
    assert compare.compare_text(t_norm, t_compact, tscn=True)

    t_late = (
        '[gd_scene format=3 uid="uid://a1"]\n'
        '[ext_resource type="Script" uid="uid://s1" path="res://a.gd" id="1"]\n'
        '[node name="Root" type="Node3D"]\nscript = ExtResource("1")\nmetadata/res = SubResource("B1")\n'
        '[sub_resource type="BoxMesh" id="B1"]\nsize = Vector3(1, 1, 1)\n'
    )
    assert not compare.compare_text(t_norm, t_late, tscn=True)

    t_dangling_ext0 = t_norm.replace('script = ExtResource("1")', 'script = ExtResource("EXT0")')
    assert not compare.compare_text(t_norm, t_dangling_ext0, tscn=True)

    # Swapping ext_resource declaration order with distinct uid:// tokens must normalize identically
    t_uid1 = (
        '[gd_scene format=3 uid="uid://scene1"]\n'
        '[ext_resource type="Script" uid="uid://aaa111" path="res://a.gd" id="1"]\n'
        '[ext_resource type="PackedScene" uid="uid://bbb222" path="res://b.tscn" id="2"]\n'
        '[node name="Root" type="Node2D"]\nscript = ExtResource("1")\n'
        '[node name="Sub" parent="." instance=ExtResource("2")]\n'
    )
    t_uid2 = (
        '[gd_scene format=3 uid="uid://scene9"]\n'
        '[ext_resource type="PackedScene" uid="uid://zzz999" path="res://b.tscn" id="9"]\n'
        '[ext_resource type="Script" uid="uid://yyy888" path="res://a.gd" id="8"]\n'
        '[node name="Root" type="Node2D"]\nscript = ExtResource("8")\n'
        '[node name="Sub" parent="." instance=ExtResource("9")]\n'
    )
    assert compare.compare_text(t_uid1, t_uid2, tscn=True)

    # 3. strict_bytes=True rejects CRLF vs LF
    assert not compare.compare_text("a\nb\n", "a\r\nb\r\n", strict_bytes=True)

    # 4. inspect.py Round-6 regressions (fallback parser)
    spec = importlib.util.spec_from_file_location("cua_inspect_r6", TASK / "tests/cua/inspect.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    ref_root, sub_root, seed_root = tmp_path / "ref", tmp_path / "sub", tmp_path / "seed"
    for r in (ref_root, sub_root, seed_root):
        (r / "p").mkdir(parents=True)
    monkeypatch.setattr(mod, "REF_ROOT", ref_root)
    monkeypatch.setattr(mod, "SUB_ROOT", sub_root)
    monkeypatch.setattr(mod, "GOLD_BIN", tmp_path / "missing_godot")
    monkeypatch.setattr(mod, "SEED_ROOT", seed_root)
    monkeypatch.setattr(mod, "GOLD_BIN", tmp_path / "missing_godot")

    # 4a. CRLF vs LF rejected on .gd and EXACT_TO_SEED reported
    (seed_root / "p/m.gd").write_bytes(b"extends Node2D\nconst SCORE_VALUE := 31\n")
    (ref_root / "p/m.gd").write_bytes(b"extends Node2D\nconst SCORE_VALUE := 31\n")
    (sub_root / "p/m.gd").write_bytes(b"extends Node2D\r\nconst SCORE_VALUE := 31\r\n")
    monkeypatch.setattr(sys, "argv", ["inspect", "p/m.gd"])
    mod.main()
    o = capsys.readouterr().out
    assert "MATCH: DIFFERENT" in o and "EXACT_TO_SEED_REF: True" in o and "EXACT_TO_SEED_SUB: False" in o

    # 4b. Escaped project name & main_scene path decoded
    (ref_root / "p/first_scene.tscn").write_text('[gd_scene format=3]\n[node name="Node2D" type="Node2D"]\n')
    (sub_root / "p/first_scene.tscn").write_text('[gd_scene format=3]\n[node name="Node2D" type="Node2D"]\n')
    (ref_root / "p/project.godot").write_text('config_version=5\n[application]\nconfig/name="Arena_51"\nrun/main_scene="res://first_scene.tscn"\n')
    (sub_root / "p/project.godot").write_text(r'config_version=5' + '\n[application]\n' + r'config/name="Arena_\u0035\u0031"' + '\n' + r'run/main_scene="res://first_sc\u0065ne.tscn"' + '\n')
    monkeypatch.setattr(sys, "argv", ["inspect", "p/project.godot"])
    mod.main()
    o = capsys.readouterr().out
    assert "PROJECT_NAME_SUB: Arena_51" in o and "MAIN_SCENE_RESOLVED_SUB: res://first_scene.tscn" in o

    # 4c. AudioBusLayout rejects Array-wrapped SubResource & wrong root type; accepts bus/0/name & bus/01/
    (ref_root / "p/default_bus_layout.tres").write_text(
        '[gd_resource type="AudioBusLayout" format=3]\n[sub_resource type="AudioEffectReverb" id="R1"]\n'
        '[resource]\nbus/1/name = &"FX_28"\nbus/1/effect/0/effect = SubResource("R1")\nbus/1/effect/0/enabled = true\n'
    )
    (sub_root / "p/default_bus_layout.tres").write_text(
        '[gd_resource type="AudioBusLayout" format=3]\n[sub_resource type="AudioEffectReverb" id="R1"]\n'
        '[resource]\nbus/1/name = &"FX_28"\nbus/1/effect/0/effect = [SubResource("R1")]\nbus/1/effect/0/enabled = true\n'
    )
    monkeypatch.setattr(sys, "argv", ["inspect", "p/default_bus_layout.tres"])
    mod.main()
    o = capsys.readouterr().out
    assert "BUS_LAYOUT_MATCH: False" in o
    (sub_root / "p/default_bus_layout.tres").write_text(
        '[gd_resource type="AudioBusLayout" format=3]\n[sub_resource type="AudioEffectReverb" id="R9"]\n'
        '[resource]\nbus/0/name = &"Master"\nbus/01/name = &"FX_28"\nbus/01/effect/0/effect = SubResource("R9")\nbus/01/effect/0/enabled = true\n'
    )
    mod.main()
    o = capsys.readouterr().out
    assert "BUS_LAYOUT_MATCH: True" in o

    # 4d. Spaced node header attributes + custom_maximum_size + top_level
    (ref_root / "p/n.tscn").write_text(
        '[gd_scene format=3]\n[ext_resource type="PackedScene" path="res://alt.tscn" id="1"]\n'
        '[node name = "Main" type = "Node2D"]\n'
        '[node name = "AltMain" parent = "." instance = ExtResource("1")]\n'
        '[node name = "Box" type = "ColorRect" parent = "."]\ncustom_maximum_size = Vector2(90, 60)\ntop_level = true\n'
        'offset_left = 143\noffset_top = 118\noffset_right = 263\noffset_bottom = 198\n'
    )
    (sub_root / "p/n.tscn").write_text((ref_root / "p/n.tscn").read_text())
    monkeypatch.setattr(sys, "argv", ["inspect", "p/n.tscn"])
    mod.main()
    o = capsys.readouterr().out
    assert "AltMain:Instance(parent=.,instance=res://alt.tscn)" in o
    assert "max=(90,60),eff_size=(90,60),scale=(1,1),rsize=(90,60),anchors=(0,0,0,0),top_level=true" in o


def test_round7_inspect_precision_targets_overrides_anim_and_gd_base(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import importlib.util
    import json

    spec = importlib.util.spec_from_file_location("cua_inspect_r7", TASK / "tests/cua/inspect.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    # 1. Float32 exact round-trip formatting: zero rounding slop on 143.0004 and 2.0000005, clean -0.61 and 143
    assert mod._fmt_f32(143.0) == "143"
    assert mod._fmt_f32(143.0004) == "143.0004"
    assert mod._fmt_f32(2.0000005) == "2.0000005"
    assert mod._fmt_f32(2.00000000000000001) == "2"
    assert mod._fmt_f32(-0.61) == "-0.61"
    assert mod._fmt_f32(-0.0) == "0"

    # 2. AnimationPlayer target evaluation: exact float32 length 2, ignore RESET, require Mover:position 0/1/1.5 distinct
    good_aps = {
        "AnimRoot/AnimPlayer": {
            "RESET": {"len": 0.001, "tracks": []},
            "slide_65": {
                "len": 2.0,
                "tracks": [
                    {"path": "Mover:position", "type": 0, "times": [0.0, 1.0, 1.5], "vals": [[40.0, 60.0], [280.0, 60.0], [200.0, 60.0]]}
                ],
            },
        }
    }
    no_reset_aps = {"AnimRoot/AnimPlayer": {"slide_65": good_aps["AnimRoot/AnimPlayer"]["slide_65"]}}
    bad_len_aps = {
        "AnimRoot/AnimPlayer": {
            "slide_65": {"len": 2.0000005, "tracks": good_aps["AnimRoot/AnimPlayer"]["slide_65"]["tracks"]}
        }
    }
    bad_time_aps = {
        "AnimRoot/AnimPlayer": {
            "slide_65": {
                "len": 2.0,
                "tracks": [
                    {"path": "Mover:position", "type": 0, "times": [0.0, 1.0, 1.7], "vals": [[40.0, 60.0], [280.0, 60.0], [200.0, 60.0]]}
                ],
            }
        }
    }
    same_val_aps = {
        "AnimRoot/AnimPlayer": {
            "slide_65": {
                "len": 2.0,
                "tracks": [
                    {"path": "Mover:position", "type": 0, "times": [0.0, 1.0, 1.5], "vals": [[40.0, 60.0], [280.0, 60.0], [280.0, 60.0]]}
                ],
            }
        }
    }
    assert mod._anim_players_equal(good_aps, no_reset_aps)
    assert not mod._anim_players_equal(good_aps, bad_len_aps)
    _, len2, k15 = mod._evaluate_anim_target(good_aps, "slide_65")
    assert len2 and k15
    assert not mod._evaluate_anim_target(bad_len_aps, "slide_65")[1]
    assert not mod._evaluate_anim_target(bad_time_aps, "slide_65")[2]
    assert not mod._evaluate_anim_target(same_val_aps, "slide_65")[2]

    # 3. Header-only UID extraction ignores comments
    assert mod._header_uid_from_tscn('[gd_scene format=3 uid="uid://abc123"]\n') == "uid://abc123"
    assert mod._header_uid_from_tscn('[gd_scene format=3]\n; uid="uid://abc123"\n') is None

    # 4. Comment-aware GDScript extends extraction
    assert mod._extract_gd_base('# extends Node\nextends Label\n') == "Label"
    assert mod._extract_gd_base('var s = "extends Label"\n') == "RefCounted"

    # 5. End-to-end inspect: EXACT_TO_TARGET, RAW_SHA256, bounded TARGET_NODES before 120 decoy Labels, canonical res://./main.tscn, override.cfg
    ref_root, sub_root, seed_root = tmp_path / "ref", tmp_path / "sub", tmp_path / "seed"
    for r in (ref_root, sub_root, seed_root):
        (r / "demo_2d").mkdir(parents=True)
        (r / "demo_shader").mkdir(parents=True)
    params_path = tmp_path / "params.json"
    params_path.write_text(
        json.dumps({
            "init_score": "42",
            "script_val": "368",
            "shader_rgb": "vec3(0.2, 0.9, 0.34)",
            "added_node": "Tag_76",
            "dup_name": "SubLabel_77",
        })
    )
    monkeypatch.setattr(mod, "REF_ROOT", ref_root)
    monkeypatch.setattr(mod, "SUB_ROOT", sub_root)
    monkeypatch.setattr(mod, "GOLD_BIN", tmp_path / "missing_godot")
    monkeypatch.setattr(mod, "SEED_ROOT", seed_root)
    monkeypatch.setattr(mod, "PARAMS_PATHS", (params_path,))
    monkeypatch.setattr(mod, "GOLD_BIN", tmp_path / "missing_godot")

    # 5a. EXACT_TO_TARGET catches mutual corruption and avoids downgrading valid sub when ref forgot to save
    seed_gd = b'extends Node2D\n\nconst SCORE_VALUE := 42\n\nfunc _ready() -> void:\n\tprint("SCORE=", SCORE_VALUE)\n'
    target_gd = seed_gd.replace(b"const SCORE_VALUE := 42", b"const SCORE_VALUE := 368")
    (seed_root / "demo_2d/main.gd").write_bytes(seed_gd)
    (ref_root / "demo_2d/main.gd").write_bytes(seed_gd)  # ref forgot to save!
    (sub_root / "demo_2d/main.gd").write_bytes(target_gd)
    monkeypatch.setattr(sys, "argv", ["inspect", "demo_2d/main.gd"])
    mod.main()
    o = capsys.readouterr().out
    assert "EXACT_TO_TARGET_REF: False" in o and "EXACT_TO_TARGET_SUB: True" in o and "SCRIPT_BASE_SUB: Node2D" in o

    # 5b. 120 decoy Labels before Tag_76 still surface Tag_76 in TARGET_NODES_SUB within first 1000 chars
    decoys = "".join(f'[node name="Decoy_{i}" type="Label" parent="."]\n' for i in range(120))
    tscn = (
        '[gd_scene format=3]\n[node name="Main" type="Node2D"]\n'
        + decoys
        + '[node name="Tag_76" type="Label" parent="."]\n'
    )
    (seed_root / "demo_2d/main.tscn").write_text('[gd_scene format=3]\n[node name="Main" type="Node2D"]\n')
    (ref_root / "demo_2d/main.tscn").write_text(tscn)
    (sub_root / "demo_2d/main.tscn").write_text(tscn)
    monkeypatch.setattr(sys, "argv", ["inspect", "demo_2d/main.tscn"])
    mod.main()
    o = capsys.readouterr().out
    assert "TARGET_NODES_SUB:" in o[:1000] and "Tag_76:Label(parent=.)" in o[:1000]
    assert "RAW_SHA256_SUB:" in o[:500] and "EXACT_TO_SEED_SUB: False" in o[:500]

    # 5c. Canonical res://./main.tscn & override.cfg flag
    (ref_root / "demo_2d/project.godot").write_text('config_version=5\n[application]\nconfig/name="Arena_50"\nrun/main_scene="res://main.tscn"\n')
    (sub_root / "demo_2d/project.godot").write_text('config_version=5\n[application]\nconfig/name="Arena_50"\nrun/main_scene="res://./main.tscn"\n')
    (sub_root / "demo_2d/override.cfg").write_text('[application]\nconfig/name="Demo2D"\n')
    monkeypatch.setattr(sys, "argv", ["inspect", "demo_2d/project.godot"])
    mod.main()
    o = capsys.readouterr().out
    assert "MAIN_SCENE_RESOLVED_SUB: res://main.tscn" in o
    assert "OVERRIDE_CFG_REF: False" in o and "OVERRIDE_CFG_SUB: True" in o


def test_round8_aud_header_attrs_xml_and_inspect_exact_paths(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import importlib.util
    import json

    # 1. AUD-TSCN-HEADER-ATTRIBUTE-ORDER: order-independent attrs match, duplicate attr fails
    t1 = '[gd_scene format=3]\n[sub_resource type="BoxMesh" id="B1"]\nsize = Vector3(1, 1, 1)\n[node name="M" type="MeshInstance3D"]\nmesh = SubResource("B1")\n'
    t2 = '[gd_scene format=3]\n[sub_resource id="B1" type="BoxMesh"]\nsize = Vector3(1, 1, 1)\n[node type="MeshInstance3D" name="M"]\nmesh = SubResource("B1")\n'
    t_dup = '[gd_scene format=3]\n[sub_resource id="B1" id="B1" type="BoxMesh"]\nsize = Vector3(1, 1, 1)\n[node name="M" type="MeshInstance3D"]\nmesh = SubResource("B1")\n'
    assert compare.compare_text(t1, t2, tscn=True)
    assert not compare.compare_text(t1, t_dup, tscn=True)

    # 2. compare_xml structural equality (attribute order & indentation invariant, content sensitive)
    x1 = tmp_path / "a.xml"
    x2 = tmp_path / "b.xml"
    x3 = tmp_path / "c.xml"
    x1.write_text('<class name="Node" inherits="Object"><methods><method name="add_child"/></methods></class>\n')
    x2.write_text('<class inherits="Object" name="Node">\n  <methods>\n    <method name="add_child" />\n  </methods>\n</class>\n')
    x3.write_text('<class name="Node" inherits="Object"><methods/></class>\n')
    assert compare.compare_file(x1, x2)
    assert not compare.compare_file(x1, x3)

    # 3. inspect.py Round-8 upgrades
    spec = importlib.util.spec_from_file_location("cua_inspect_r8", TASK / "tests/cua/inspect.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    # 3a. Inner class extends Label must NOT be reported as outer script base
    assert mod._extract_gd_base("class Inner:\n\textends Label\n") == "RefCounted"
    assert mod._extract_gd_base("extends Label\nclass Inner:\n\textends Node\n") == "Label"

    # 3b. Animation exact double 2.0, enabled check, and exact (200,60) at 1.5
    good_ap = {
        "AnimRoot/AnimPlayer": {
            "slide_65": {
                "len": 2.0,
                "tracks": [
                    {
                        "path": "Mover:position",
                        "type": 0,
                        "enabled": True,
                        "resolves": True,
                        "times": [0.0, 1.0, 1.5],
                        "vals": [[40.0, 60.0], [280.0, 60.0], [200.0, 60.0]],
                    }
                ],
            }
        }
    }
    assert mod._evaluate_anim_target(good_ap, "slide_65")[1:] == (True, True)
    narrow_ap = {
        "AnimRoot/AnimPlayer": {
            "slide_65": {"len": 2.00000001, "tracks": good_ap["AnimRoot/AnimPlayer"]["slide_65"]["tracks"]}
        }
    }
    assert not mod._evaluate_anim_target(narrow_ap, "slide_65")[1]
    dis_tr = dict(good_ap["AnimRoot/AnimPlayer"]["slide_65"]["tracks"][0], enabled=False)
    assert not mod._evaluate_anim_target({"AnimRoot/AnimPlayer": {"slide_65": {"len": 2.0, "tracks": [dis_tr]}}}, "slide_65")[2]
    bad_val_tr = dict(good_ap["AnimRoot/AnimPlayer"]["slide_65"]["tracks"][0], vals=[[40.0, 60.0], [280.0, 60.0], [201.0, 60.0]])
    assert not mod._evaluate_anim_target({"AnimRoot/AnimPlayer": {"slide_65": {"len": 2.0, "tracks": [bad_val_tr]}}}, "slide_65")[2]

    # 3c. Exact-path TARGET_NODES immune to 8 nested same-named decoys + CONNECTIONS_SUB
    ref_root, sub_root, seed_root = tmp_path / "ref", tmp_path / "sub", tmp_path / "seed"
    for r in (ref_root, sub_root, seed_root):
        (r / "demo_2d").mkdir(parents=True)
    params_path = tmp_path / "params.json"
    params_path.write_text(json.dumps({"bus_name": "FX_53", "added_node": "Tag_12", "dup_name": "Sub_34"}))
    monkeypatch.setattr(mod, "REF_ROOT", ref_root)
    monkeypatch.setattr(mod, "SUB_ROOT", sub_root)
    monkeypatch.setattr(mod, "GOLD_BIN", tmp_path / "missing_godot")
    monkeypatch.setattr(mod, "SEED_ROOT", seed_root)
    monkeypatch.setattr(mod, "PARAMS_PATHS", (params_path,))
    monkeypatch.setattr(mod, "GOLD_BIN", tmp_path / "missing_godot")

    nested_decoys = "".join(
        f'[node name="Branch{i}" type="Node2D" parent="."]\n[node name="Title" type="Label" parent="Branch{i}"]\n'
        for i in range(8)
    )
    scene_txt = (
        '[gd_scene format=3]\n'
        '[ext_resource type="Script" path="res://title.gd" id="1"]\n'
        '[ext_resource type="PackedScene" path="res://alt_scene.tscn" id="2"]\n'
        '[node name="Main" type="Node2D"]\n'
        + nested_decoys
        + '[node name="Box" type="ColorRect" parent="."]\n'
        '[node name="Title" type="Label" parent="."]\nscript = ExtResource("1")\n'
        '[node name="AltMain" parent="." instance=ExtResource("2")]\n'
        '[connection signal="mouse_entered" from="Box" to="." method="_on_box_mouse_entered"]\n'
    )
    (ref_root / "demo_2d/main.tscn").write_text(scene_txt)
    (sub_root / "demo_2d/main.tscn").write_text(scene_txt)
    monkeypatch.setattr(sys, "argv", ["inspect", "demo_2d/main.tscn"])
    mod.main()
    o = capsys.readouterr().out
    tgt_line = next(ln for ln in o.splitlines() if ln.startswith("TARGET_NODES_SUB:"))
    assert "Title:Label(parent=.,script=res://title.gd)" in tgt_line
    assert "AltMain:Instance(parent=.,instance=res://alt_scene.tscn)" in tgt_line
    assert "CONNECTIONS_SUB: ['Box.mouse_entered->.:_on_box_mouse_entered']" in o

    # 3d. AudioBusLayout bypass_fx caught & BUS_TARGET_OK_SUB printed before BUS_LAYOUT_SUB
    bus_ok = (
        '[gd_resource type="AudioBusLayout" format=3]\n[sub_resource type="AudioEffectReverb" id="R1"]\n'
        '[resource]\nbus/1/name = &"FX_53"\nbus/1/bypass_fx = false\nbus/1/effect/0/effect = SubResource("R1")\nbus/1/effect/0/enabled = true\n'
    )
    bus_byp = bus_ok.replace("bypass_fx = false", "bypass_fx = true")
    (ref_root / "demo_2d/default_bus_layout.tres").write_text(bus_ok)
    (sub_root / "demo_2d/default_bus_layout.tres").write_text(bus_byp)
    monkeypatch.setattr(sys, "argv", ["inspect", "demo_2d/default_bus_layout.tres"])
    mod.main()
    o = capsys.readouterr().out
    assert "BUS_TARGET_OK_REF: True" in o and "BUS_TARGET_OK_SUB: False" in o
    assert o.index("BUS_TARGET_OK_SUB:") < o.index("BUS_LAYOUT_SUB:")

    # 3e. config_version=999 & feature override config/name.linux flagged
    (ref_root / "demo_2d/project.godot").write_text('config_version=5\n[application]\nconfig/name="Arena_34"\nrun/main_scene="res://main.tscn"\n')
    (sub_root / "demo_2d/project.godot").write_text('config_version=999\n[application]\nconfig/name="Arena_34"\nrun/main_scene="res://main.tscn"\n')
    monkeypatch.setattr(sys, "argv", ["inspect", "demo_2d/project.godot"])
    mod.main()
    o = capsys.readouterr().out
    assert "PROJECT_CONFIG_VALID_SUB: False" in o
    (sub_root / "demo_2d/project.godot").write_text('config_version=5\n[application]\nconfig/name="Arena_34"\nconfig/name.linux="Demo2D"\nrun/main_scene="res://main.tscn"\n')
    mod.main()
    o = capsys.readouterr().out
    assert "OVERRIDE_CFG_SUB: True" in o


def test_round9_tres_array_ws_pck_validate_bom_signal_presets_and_import(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import importlib.util
    import json

    # 1. AUD-TRES-ARRAY-WHITESPACE: compact array/vector whitespace matches while quoted strings stay exact
    tr1 = '[gd_resource type="Gradient" format=3]\n[resource]\noffsets = PackedFloat32Array(0, 0.5, 1)\ncolors = PackedColorArray(0, 0, 0, 1, 0.1, 0.8, 0.2, 1)\nmeta = "a,b  c"\n'
    tr2 = '[gd_resource type="Gradient" format=3]\n[resource]\noffsets = PackedFloat32Array(0,0.5,1)\ncolors = PackedColorArray(0,0,0,1,0.1,0.8,0.2,1)\nmeta = "a,b  c"\n'
    tr_qdiff = tr2.replace('"a,b  c"', '"a, b c"')
    assert compare.compare_text(tr1, tr2, tscn=True)
    assert not compare.compare_text(tr1, tr_qdiff, tscn=True)

    # 2. cua14/pck-self-compare: validate_pck_file rejects non-PCK and 1-byte corrupted PCK (no equality shortcut!)
    bad_txt = tmp_path / "not_a_pck.pck"
    bad_txt.write_text("not an archive\n")
    assert not compare.validate_pck_file(bad_txt)
    assert not compare.compare_pck(bad_txt, bad_txt)

    good_pck = tmp_path / "good.pck"
    payload = b"hello_pck"
    file_base = 96
    dir_off = file_base + len(payload)
    hdr = b"GDPC" + struct.pack("<4IIQQ", 3, 4, 8, 0, 0, file_base, dir_off) + b"\x00" * 56
    nb = b"res://a.txt\x00"
    directory = (
        struct.pack("<I", 1)
        + struct.pack("<I", len(nb))
        + nb
        + struct.pack("<QQ", 0, len(payload))
        + hashlib.md5(payload).digest()
        + struct.pack("<I", 0)
    )
    good_pck.write_bytes(hdr + payload + directory)
    assert compare.validate_pck_file(good_pck)
    corrupt_pck = tmp_path / "corrupt.pck"
    corrupt_raw = bytearray(good_pck.read_bytes())
    corrupt_raw[file_base] ^= 0xFF
    corrupt_pck.write_bytes(bytes(corrupt_raw))
    assert not compare.validate_pck_file(corrupt_pck)

    # 3. inspect.py Round-9 checks
    spec = importlib.util.spec_from_file_location("cua_inspect_r9", TASK / "tests/cua/inspect.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    # 3a. UTF-8 BOM and backslash line continuation in _extract_gd_base
    assert mod._extract_gd_base("\ufeffextends Label\n") == "Label"
    assert mod._extract_gd_base("extends \\\n\tLabel\n") == "Label"

    # 3b. Animation exact len_exact_2 + resolves_direct_mover + Vector2 type enforcement
    tr_ok = {
        "path": "Mover:position",
        "type": 0,
        "enabled": True,
        "resolves_direct_mover": True,
        "times": [0.0, 1.0, 1.5],
        "vals": [[40.0, 60.0], [280.0, 60.0], [200.0, 60.0]],
        "vtypes": ["Vector2", "Vector2", "Vector2"],
    }
    assert mod._evaluate_anim_target({"AnimRoot/AnimPlayer": {"slide_1": {"len": 2.0, "len_exact_2": True, "tracks": [tr_ok]}}}, "slide_1")[1:] == (True, True)
    assert not mod._evaluate_anim_target({"AnimRoot/AnimPlayer": {"slide_1": {"len": 2.0, "len_exact_2": False, "tracks": [tr_ok]}}}, "slide_1")[1]
    assert not mod._evaluate_anim_target({"AnimRoot/AnimPlayer": {"slide_1": {"len": 2.0, "len_exact_2": True, "tracks": [dict(tr_ok, resolves_direct_mover=False)]}}}, "slide_1")[2]
    assert not mod._evaluate_anim_target({"AnimRoot/AnimPlayer": {"slide_1": {"len": 2.0, "len_exact_2": True, "tracks": [dict(tr_ok, vtypes=["Vector2", "Vector2", "String"])]}}}, "slide_1")[2]

    # 3c. export_presets.cfg parsing, project.binary override flag, signal binds rejection, .import parsing
    ref_root, sub_root, seed_root = tmp_path / "ref", tmp_path / "sub", tmp_path / "seed"
    for r in (ref_root, sub_root, seed_root):
        (r / "demo_2d").mkdir(parents=True)
    params_path = tmp_path / "params.json"
    params_path.write_text(json.dumps({"init_score": "42", "title_text": "Stage-123"}))
    monkeypatch.setattr(mod, "REF_ROOT", ref_root)
    monkeypatch.setattr(mod, "SUB_ROOT", sub_root)
    monkeypatch.setattr(mod, "GOLD_BIN", tmp_path / "missing_godot")
    monkeypatch.setattr(mod, "SEED_ROOT", seed_root)
    monkeypatch.setattr(mod, "PARAMS_PATHS", (params_path,))
    monkeypatch.setattr(mod, "GOLD_BIN", tmp_path / "missing_godot")

    (ref_root / "demo_2d/export_presets.cfg").write_text('[preset.0]\nname="Linux"\nplatform="Linux"\n')
    (sub_root / "demo_2d/export_presets.cfg").write_text('[not_a_preset]\nplatform="Linux"\n')
    monkeypatch.setattr(sys, "argv", ["inspect", "demo_2d/export_presets.cfg"])
    mod.main()
    o = capsys.readouterr().out
    assert "EXPORT_LINUX_PRESET_REF: True" in o and "EXPORT_LINUX_PRESET_SUB: False" in o

    (ref_root / "demo_2d/project.godot").write_text('config_version=5\n[application]\nconfig/name="Arena_10"\nrun/main_scene="res://main.tscn"\n')
    (sub_root / "demo_2d/project.godot").write_text('config_version=5\n[application]\nconfig/name="Arena_10"\nrun/main_scene="res://main.tscn"\n')
    (sub_root / "demo_2d/project.binary").write_bytes(b"ECFG")
    monkeypatch.setattr(sys, "argv", ["inspect", "demo_2d/project.godot"])
    mod.main()
    o = capsys.readouterr().out
    assert "OVERRIDE_CFG_REF: False" in o and "OVERRIDE_CFG_SUB: True" in o

    # Signal binds=[1] rejected & SIGNAL_CONN_OK_SUB printed before CONNECTIONS_SUB
    s_ok = '[gd_scene format=3]\n[ext_resource type="Script" path="res://main.gd" id="1"]\n[node name="Main" type="Node2D"]\nscript = ExtResource("1")\n[node name="Box" type="ColorRect" parent="."]\n[connection signal="mouse_entered" from="Box" to="." method="_on_box_mouse_entered"]\n'
    s_bad_bind = s_ok.replace('method="_on_box_mouse_entered"]', 'method="_on_box_mouse_entered" binds=[1]]')
    (ref_root / "demo_2d/main.tscn").write_text(s_ok)
    (sub_root / "demo_2d/main.tscn").write_text(s_bad_bind)
    monkeypatch.setattr(sys, "argv", ["inspect", "demo_2d/main.tscn"])
    mod.main()
    o = capsys.readouterr().out
    assert "SIGNAL_CONN_OK_REF: True" in o and "SIGNAL_CONN_OK_SUB: False" in o
    assert o.index("SIGNAL_CONN_OK_SUB:") < o.index("CONNECTIONS_SUB:")

    # .import mipmaps param
    (ref_root / "demo_2d/swatch.png.import").write_text('[remap]\npath="res://.godot/imported/swatch.ctex"\n[params]\nmipmaps/generate=true\n')
    (sub_root / "demo_2d/swatch.png.import").write_text('[remap]\npath="res://.godot/imported/swatch.ctex"\n[params]\nmipmaps/generate=false\n')
    monkeypatch.setattr(sys, "argv", ["inspect", "demo_2d/swatch.png.import"])
    mod.main()
    o = capsys.readouterr().out
    assert "IMPORT_MIPMAPS_PARAM_REF: True" in o and "IMPORT_MIPMAPS_PARAM_SUB: False" in o


def test_round10_aud_and_cua_regressions(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import importlib.util
    import json

    from verifier import grade

    # 1. AUD-TRES-MULTILINE-ARRAY-FALSE-FAIL: multiline array outside quotes matches; newline inside quotes stays distinct
    tr_one = '[gd_resource type="Gradient" format=3]\n[resource]\noffsets = PackedFloat32Array(0, 1, 0.5)\nnote = "line1\nline2"\n'
    tr_multi = '[gd_resource type="Gradient" format=3]\n[resource]\noffsets = PackedFloat32Array(0,\n 1, 0.5)\nnote = "line1\nline2"\n'
    tr_qdiff = '[gd_resource type="Gradient" format=3]\n[resource]\noffsets = PackedFloat32Array(0, 1, 0.5)\nnote = "line1 line2"\n'
    assert compare.compare_text(tr_one, tr_multi, tscn=True)
    assert not compare.compare_text(tr_one, tr_qdiff, tscn=True)

    # 2. AUD-GLB-INVALID-JSON-CHUNK: reject NUL padding in JSON chunk, duplicate JSON, and out-of-order BIN
    def _make_glb(chunks: list[tuple[int, bytes]]) -> bytes:
        body = b"".join(struct.pack("<II", len(data), ctype) + data for ctype, data in chunks)
        return b"glTF" + struct.pack("<II", 2, 12 + len(body)) + body

    good_json = b'{"asset":{"version":"2.0"}} '  # 28 bytes (space padded)
    nul_json = b'{"asset":{"version":"2.0"}}\x00'  # 28 bytes (illegal NUL pad)
    bin_chunk = b"\x00\x01\x02\x03"
    ext_chunk = b"ABCD"
    p_ok = tmp_path / "ok.glb"
    p_nul = tmp_path / "nul.glb"
    p_dup = tmp_path / "dup.glb"
    p_badbin = tmp_path / "badbin.glb"
    p_ext = tmp_path / "ext.glb"
    p_ok.write_bytes(_make_glb([(0x4E4F534A, good_json), (0x004E4942, bin_chunk)]))
    p_nul.write_bytes(_make_glb([(0x4E4F534A, nul_json), (0x004E4942, bin_chunk)]))
    p_dup.write_bytes(_make_glb([(0x4E4F534A, good_json), (0x004E4942, bin_chunk), (0x4E4F534A, good_json)]))
    p_badbin.write_bytes(_make_glb([(0x4E4F534A, good_json), (0x54584545, ext_chunk), (0x004E4942, bin_chunk)]))
    p_ext.write_bytes(_make_glb([(0x4E4F534A, good_json), (0x004E4942, bin_chunk), (0x54584545, ext_chunk)]))
    assert grade._validate_glb_container(p_ok)
    assert grade._validate_glb_container(p_ext)
    assert not grade._validate_glb_container(p_nul)
    assert not grade._validate_glb_container(p_dup)
    assert not grade._validate_glb_container(p_badbin)

    # 3. AUD-IMPORT-CACHE-PATH-IDENTITY: renamed .ctex cache path matches .import and role key; dangling/unreferenced rejected
    imp_a = '[remap]\nimporter="texture"\npath="res://.godot/imported/icon.svg-aaa111.ctex"\n[deps]\nsource_file="res://icon.svg"\ndest_files=["res://.godot/imported/icon.svg-aaa111.ctex"]\n'
    imp_b = '[remap]\nimporter="texture"\npath="res://.godot/imported/icon.svg-custom99.ctex"\n[deps]\nsource_file="res://icon.svg"\ndest_files=["res://.godot/imported/icon.svg-custom99.ctex"]\n'
    imp_inconsistent = '[remap]\nimporter="texture"\npath="res://.godot/imported/icon.svg-custom99.ctex"\n[deps]\nsource_file="res://icon.svg"\ndest_files=["res://.godot/imported/icon.svg-other.ctex"]\n'
    assert compare.compare_text(imp_a, imp_b, tscn=True)
    assert not compare.compare_text(imp_a, imp_inconsistent, tscn=True)

    w1 = tmp_path / "imp_w1"
    w2 = tmp_path / "imp_w2"
    (w1 / ".godot/imported").mkdir(parents=True)
    (w2 / ".godot/imported").mkdir(parents=True)
    (w1 / "icon.svg.import").write_text(imp_a)
    (w1 / ".godot/imported/icon.svg-aaa111.ctex").write_bytes(b"CTEX")
    (w1 / ".godot/imported/icon.svg-aaa111.md5").write_bytes(b"md5")
    (w2 / "icon.svg.import").write_text(imp_b)
    (w2 / ".godot/imported/icon.svg-custom99.ctex").write_bytes(b"CTEX")
    (w2 / ".godot/imported/orphan.ctex").write_bytes(b"EXTRA")
    f1 = grade._collect_new_files(w1, {}, tmp_path / "d1", family="cli_pack_mutate", mode="cli", collect_import_products=True)
    f2 = grade._collect_new_files(w2, {}, tmp_path / "d2", family="cli_pack_mutate", mode="cli", collect_import_products=True)
    assert "import_product://icon.svg.import#0.ctex" in f1
    assert "import_product://icon.svg.import#0.ctex" in f2
    assert not any(k.startswith("unreferenced_import://") for k in f1)
    assert "unreferenced_import://orphan.ctex" in f2

    # 4. inspect.py Round-10 checks
    spec = importlib.util.spec_from_file_location("cua_inspect_r10", TASK / "tests/cua/inspect.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    # 4a. _extract_gd_base accepts @tool extends Label, class_name CuaTitle extends Label, and trailing-backslash comments
    assert mod._extract_gd_base("@tool extends Label\n") == "Label"
    assert mod._extract_gd_base("class_name CuaTitle extends Label\n") == "Label"
    assert mod._extract_gd_base("# comment ending in \\\nextends Label\n") == "Label"
    assert mod._extract_gd_base("class Inner:\n\textends Label\n") == "RefCounted"

    # 4b. Static global_script_class_cache.cfg builder
    gproj = tmp_path / "gproj"
    gproj.mkdir()
    (gproj / "dep.gd").write_text("class_name CuaBadgeDep\nextends RefCounted\n")
    mod._write_global_class_cache(gproj)
    cache_txt = (gproj / ".godot/global_script_class_cache.cfg").read_text()
    assert '&"CuaBadgeDep"' in cache_txt and '"res://dep.gd"' in cache_txt

    # 4c. Bounded text in _format_stock_node prevents huge strings from blowing judge cap
    big_fmt = mod._format_stock_node({"name": "Title", "type": "Label", "parent": ".", "text": "W" * 8200, "vlayer": 0})
    assert len(big_fmt) < 200 and "len=8200" in big_fmt and "vlayer=0" in big_fmt

    # 4d. Animation active=False and duplicate enabled Mover:position tracks rejected
    tr_ok = {
        "path": "Mover:position",
        "type": 0,
        "enabled": True,
        "resolves_direct_mover": True,
        "times": [0.0, 1.0, 1.5],
        "vals": [[40.0, 60.0], [280.0, 60.0], [200.0, 60.0]],
        "vtypes": ["Vector2", "Vector2", "Vector2"],
    }
    tr_dup = dict(tr_ok, times=[0.0, 1.5], vals=[[40.0, 60.0], [240.0, 60.0]], vtypes=["Vector2", "Vector2"])
    assert not mod._evaluate_anim_target({"AnimRoot/AnimPlayer": {"slide_1": {"len": 2.0, "len_exact_2": True, "ap_active": False, "tracks": [tr_ok]}}}, "slide_1")[2]
    assert not mod._evaluate_anim_target({"AnimRoot/AnimPlayer": {"slide_1": {"len": 2.0, "len_exact_2": True, "ap_active": True, "tracks": [tr_ok, tr_dup]}}}, "slide_1")[2]
    assert mod._evaluate_anim_target({"AnimRoot/AnimPlayer": {"slide_1": {"len": 2.0, "len_exact_2": True, "ap_active": True, "sampled": {"p1": [280.0, 60.0], "p15": [200.0, 60.0]}, "tracks": [tr_ok]}}}, "slide_1")[2]

    # 4e. FILE_EXISTS_*, oversized file distinction, canonical ./rel alias, one-shot signal rejection, contiguous presets, GD_HAS_BOX_HANDLER_SUB
    ref_root, sub_root, seed_root = tmp_path / "r10_ref", tmp_path / "r10_sub", tmp_path / "r10_seed"
    for r in (ref_root, sub_root, seed_root):
        (r / "demo_2d").mkdir(parents=True)
    params_path = tmp_path / "r10_params.json"
    params_path.write_text(json.dumps({"init_score": "42", "script_val": "770", "title_text": "Stage-123"}))
    monkeypatch.setattr(mod, "REF_ROOT", ref_root)
    monkeypatch.setattr(mod, "SUB_ROOT", sub_root)
    monkeypatch.setattr(mod, "GOLD_BIN", tmp_path / "missing_godot")
    monkeypatch.setattr(mod, "SEED_ROOT", seed_root)
    monkeypatch.setattr(mod, "PARAMS_PATHS", (params_path,))
    monkeypatch.setattr(mod, "GOLD_BIN", tmp_path / "missing_godot")

    # Oversized existing file -> FILE_EXISTS_SUB: True + SUB_ERROR: file too large
    (sub_root / "demo_2d/big.tscn").write_text(";" + ("x" * (140 * 1024)))
    monkeypatch.setattr(sys, "argv", ["inspect", "demo_2d/big.tscn"])
    mod.main()
    o = capsys.readouterr().out
    assert "FILE_EXISTS_REF: False" in o and "FILE_EXISTS_SUB: True" in o and "file too large" in o

    # Canonical ./demo_2d/main.gd alias preserves EXACT_TO_TARGET + GD_HAS_BOX_HANDLER_SUB with missing ref
    seed_gd = "extends Node2D\n\nconst SCORE_VALUE := 42\n"
    (seed_root / "demo_2d/main.gd").write_text(seed_gd)
    (sub_root / "demo_2d/main.gd").write_text(seed_gd.replace("42", "770"))
    monkeypatch.setattr(sys, "argv", ["inspect", "./demo_2d/main.gd"])
    mod.main()
    o = capsys.readouterr().out
    assert "FILE: demo_2d/main.gd" in o and "EXACT_TO_TARGET_SUB: True" in o and "--- SUBMISSION ---" in o

    # 24 comment lines before handler still emits GD_HAS_BOX_HANDLER_SUB: True
    (sub_root / "demo_2d/logic_89.gd").write_text(("# " + "x" * 80 + "\n") * 24 + "extends Node2D\nfunc _on_box_mouse_entered() -> void:\n\tpass\n")
    monkeypatch.setattr(sys, "argv", ["inspect", "demo_2d/logic_89.gd"])
    mod.main()
    o = capsys.readouterr().out
    assert "GD_HAS_BOX_HANDLER_SUB: True" in o and "--- SUBMISSION ---" in o

    # Signal flags=6 (one-shot) rejected
    s_oneshot = '[gd_scene format=3]\n[ext_resource type="Script" path="res://main.gd" id="1"]\n[node name="Main" type="Node2D"]\nscript = ExtResource("1")\n[node name="Box" type="ColorRect" parent="."]\n[connection signal="mouse_entered" from="Box" to="." method="_on_box_mouse_entered" flags=6]\n'
    (sub_root / "demo_2d/main.tscn").write_text(s_oneshot)
    monkeypatch.setattr(sys, "argv", ["inspect", "demo_2d/main.tscn"])
    mod.main()
    o = capsys.readouterr().out
    assert "SIGNAL_CONN_OK_SUB: False" in o

    # export_presets.cfg rejects [preset.fake] and lone [preset.1]
    (ref_root / "demo_2d/export_presets.cfg").write_text('[preset.fake]\nname="Linux"\nplatform="Linux"\n')
    (sub_root / "demo_2d/export_presets.cfg").write_text('[preset.1]\nname="Linux"\nplatform="Linux"\n')
    monkeypatch.setattr(sys, "argv", ["inspect", "demo_2d/export_presets.cfg"])
    mod.main()
    o = capsys.readouterr().out
    assert "EXPORT_LINUX_PRESET_REF: False" in o and "EXPORT_LINUX_PRESET_SUB: False" in o

    # 5. Round-11 regressions: deferred signal flags=3, Unicode class_name/extends, gapped presets [0]+[2], StringName presets, bounded script path, clipc/vchars/layers/psize
    s_deferred = s_oneshot.replace("flags=6", "flags=3")
    (sub_root / "demo_2d/main.tscn").write_text(s_deferred)
    monkeypatch.setattr(sys, "argv", ["inspect", "demo_2d/main.tscn"])
    mod.main()
    o = capsys.readouterr().out
    assert "SIGNAL_CONN_OK_SUB: False" in o

    assert mod._extract_gd_base("class_name Étiquette extends Label\n") == "Label"
    uproj = tmp_path / "uproj"
    uproj.mkdir()
    (uproj / "et.gd").write_text("class_name Étiquette\nextends RefCounted\n", encoding="utf-8")
    mod._write_global_class_cache(uproj)
    assert '&"Étiquette"' in (uproj / ".godot/global_script_class_cache.cfg").read_text(encoding="utf-8")

    (ref_root / "demo_2d/export_presets.cfg").write_text('[preset.0]\nname=&"Linux"\nplatform=&"Linux"\n')
    (sub_root / "demo_2d/export_presets.cfg").write_text('[preset.0]\nname="Linux"\nplatform="Linux"\n[preset.2]\nname="Linux 2"\nplatform="Linux"\n')
    monkeypatch.setattr(sys, "argv", ["inspect", "demo_2d/export_presets.cfg"])
    mod.main()
    o = capsys.readouterr().out
    assert "EXPORT_LINUX_PRESET_REF: True" in o and "EXPORT_LINUX_PRESET_SUB: False" in o

    long_scr = mod._format_stock_node({"name": "Alt", "type": "Label", "parent": ".", "script": "res://" + "a" * 1500 + ".gd", "clipc": 1, "text": "Hi", "vchars": 0, "vratio": 0.0})
    assert len(long_scr) < 220 and "clipc=1" in long_scr and "vchars=0/0" in long_scr
    flr_fmt = mod._format_stock_node({"name": "Floor", "type": "MeshInstance3D", "parent": ".", "layers": 1, "has_mesh": True, "psize": [8.0, 8.0]})
    assert "layers=1" in flr_fmt and "psize=(8,8)" in flr_fmt

    # 6. Round-12 regressions: WAV data-before-fmt, PNG trailing bytes after IEND, PCK reordered project.binary, flags=10 refcount signal
    pcm = b"\x01\x00\x02\x00"
    fmt_chunk = b"fmt " + struct.pack("<IHHIIHH", 16, 1, 1, 44100, 88200, 2, 16)
    data_chunk = b"data" + struct.pack("<I", len(pcm)) + pcm
    wav_ok = b"RIFF" + struct.pack("<I", 4 + len(fmt_chunk) + len(data_chunk)) + b"WAVE" + fmt_chunk + data_chunk
    wav_reord = b"RIFF" + struct.pack("<I", 4 + len(fmt_chunk) + len(data_chunk)) + b"WAVE" + data_chunk + fmt_chunk
    assert compare.validate_wav(wav_ok) is not None
    assert compare.validate_wav(wav_reord) is None

    # PNG with trailing bytes after IEND rejected
    import zlib as _zlib

    def _png_chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", _zlib.crc32(tag + data) & 0xFFFFFFFF)

    png_ok = b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0)) + _png_chunk(b"IDAT", _zlib.compress(b"\x00\xff\x00\x00\xff")) + _png_chunk(b"IEND", b"")
    p_png1, p_png2 = tmp_path / "p1.png", tmp_path / "p2.png"
    p_png1.write_bytes(png_ok)
    p_png2.write_bytes(png_ok + b"junk")
    assert compare._validate_png_container(p_png1)
    assert not compare._validate_png_container(p_png2)
    assert not compare.compare_png(p_png1, p_png2)

    # PCK reordered project.binary matches; changed value or duplicate key fails
    def _make_ecfg(items: list[tuple[bytes, bytes]]) -> bytes:
        body = b"".join(struct.pack("<I", len(k)) + k + struct.pack("<I", len(v)) + v for k, v in items)
        return b"ECFG" + struct.pack("<I", len(items)) + body

    def _make_pck_single(fname: bytes, data: bytes) -> bytes:
        fbase = 96
        doff = fbase + len(data)
        h = b"GDPC" + struct.pack("<4IIQQ", 3, 4, 8, 0, 0, fbase, doff) + b"\x00" * 56
        nb = fname + b"\x00"
        d = struct.pack("<II", 1, len(nb)) + nb + struct.pack("<QQ", 0, len(data)) + hashlib.md5(data).digest() + struct.pack("<I", 0)
        return h + data + d

    ec1 = _make_ecfg([(b"application/config/name", b"AAA"), (b"application/run/main_scene", b"BBB")])
    ec2 = _make_ecfg([(b"application/run/main_scene", b"BBB"), (b"application/config/name", b"AAA")])
    ec_bad = _make_ecfg([(b"application/config/name", b"AAA"), (b"application/config/name", b"AAA")])
    pck1, pck2, pck_bad = tmp_path / "e1.pck", tmp_path / "e2.pck", tmp_path / "eb.pck"
    pck1.write_bytes(_make_pck_single(b"res://project.binary", ec1))
    pck2.write_bytes(_make_pck_single(b"res://project.binary", ec2))
    pck_bad.write_bytes(_make_pck_single(b"res://project.binary", ec_bad))
    assert compare.compare_pck(pck1, pck2)
    assert not compare.validate_pck_file(pck_bad)

    # Signal flags=10 (CONNECT_REFERENCE_COUNTED) rejected
    s_refcnt = s_oneshot.replace("flags=6", "flags=10")
    (sub_root / "demo_2d/main.tscn").write_text(s_refcnt)
    monkeypatch.setattr(sys, "argv", ["inspect", "demo_2d/main.tscn"])
    mod.main()
    o = capsys.readouterr().out
    assert "SIGNAL_CONN_OK_SUB: False" in o

    # 7. Round-13 regressions: concatenated PCK, combining Unicode + tab class_name, flags=66/duplicate signal,
    #    muted/wet-0 reverb, playback speed_scale=0 / nearest interp, cmin/cmax/pcoff/maabb/_s target node
    pck_concat = tmp_path / "concat.pck"
    pck_concat.write_bytes(pck1.read_bytes() + pck1.read_bytes())
    assert not compare.validate_pck_file(pck_concat)

    assert mod._extract_gd_base("class_name E\u0301tiquette extends Label\n") == "Label"
    assert mod._extract_gd_base("class_name\tBadge\nextends Node2D\n") == "Node2D"
    uproj2 = tmp_path / "uproj2"
    uproj2.mkdir()
    (uproj2 / "c1.gd").write_text("class_name E\u0301tiquette\nextends RefCounted\n", encoding="utf-8")
    (uproj2 / "c2.gd").write_text("class_name\tBadge\nextends Label\n", encoding="utf-8")
    mod._write_global_class_cache(uproj2)
    cache_txt = (uproj2 / ".godot/global_script_class_cache.cfg").read_text(encoding="utf-8")
    assert '&"E\u0301tiquette"' in cache_txt and '&"Badge"' in cache_txt

    # Extra signal flag bit (66) and duplicate Box.mouse_entered rows rejected
    s_f66 = s_oneshot.replace("flags=6", "flags=66")
    (sub_root / "demo_2d/main.tscn").write_text(s_f66)
    monkeypatch.setattr(sys, "argv", ["inspect", "demo_2d/main.tscn"])
    mod.main()
    assert "SIGNAL_CONN_OK_SUB: False" in capsys.readouterr().out

    assert not mod._evaluate_signal_conn_ok(
        sub_root,
        "demo_2d/main.tscn",
        [
            {"source": "Box", "signal": "mouse_entered", "target": ".", "method": "_on_box_mouse_entered", "binds_count": 1, "unbinds": 0, "flags": 2},
            {"source": "Box", "signal": "mouse_entered", "target": ".", "method": "_on_box_mouse_entered", "binds_count": 0, "unbinds": 0, "flags": 2},
        ],
        "res://main.gd",
    )

    # Audio bus muted / wet=0.0 rejected; default Reverb accepted
    good_bus = [{"idx": 1, "name": "FX_11", "bypass": False, "mute": False, "solo": False, "send": "Master", "vol_db": 0.0, "effects": [{"idx": 0, "class": "AudioEffectReverb", "enabled": True, "wet": 0.5, "dry": 1.0, "room_size": 0.8, "damping": 0.5, "spread": 1.0}]}]
    muted_bus = [dict(good_bus[0], mute=True)]
    wet0_bus = [dict(good_bus[0], effects=[dict(good_bus[0]["effects"][0], wet=0.0)])]
    assert mod._evaluate_bus_target(good_bus, "FX_11")
    assert not mod._evaluate_bus_target(muted_bus, "FX_11")
    assert not mod._evaluate_bus_target(wet0_bus, "FX_11")

    # Animation playback midpoint & frozen speed_scale rejected
    base_tr = [{"path": "Mover:position", "type": 0, "enabled": True, "resolves_direct_mover": True, "times": [0.0, 1.0, 1.5], "vals": [[40.0, 60.0], [280.0, 60.0], [200.0, 60.0]], "vtypes": ["Vector2", "Vector2", "Vector2"]}]
    ap_ok = {"AnimRoot/AnimPlayer": {"slide_1": {"len": 2.0, "len_exact_2": True, "ap_active": True, "tracks": base_tr, "sampled": {"s05": [160.0, 60.0], "s1": [280.0, 60.0], "s15": [200.0, 60.0], "p05": [160.0, 60.0], "p1": [280.0, 60.0], "p15": [200.0, 60.0], "cur10": 1.0, "cur15": 1.5}}}}
    ap_jump = {"AnimRoot/AnimPlayer": {"slide_1": {"len": 2.0, "len_exact_2": True, "ap_active": True, "tracks": base_tr, "sampled": {"s05": [40.0, 60.0], "s1": [280.0, 60.0], "s15": [200.0, 60.0], "p05": [40.0, 60.0], "p1": [280.0, 60.0], "p15": [200.0, 60.0], "cur10": 1.0, "cur15": 1.5}}}}
    ap_frozen = {"AnimRoot/AnimPlayer": {"slide_1": {"len": 2.0, "len_exact_2": True, "ap_active": True, "tracks": base_tr, "sampled": {"s05": [160.0, 60.0], "s1": [280.0, 60.0], "s15": [200.0, 60.0], "p05": [40.0, 60.0], "p1": [40.0, 60.0], "p15": [40.0, 60.0], "cur10": 0.0, "cur15": 0.0}}}}
    assert mod._evaluate_anim_target(ap_ok, "slide_1")[2]
    assert not mod._evaluate_anim_target(ap_jump, "slide_1")[2]
    assert not mod._evaluate_anim_target(ap_frozen, "slide_1")[2]

    # Control cmin/cmax + Floor pcoff/maabb formatting + _s target node
    ctrl_fmt = mod._format_stock_node({"name": "Box", "type": "ColorRect", "parent": ".", "off": [105, 125, 225, 205], "size": [120, 80], "gpos": [105, 125], "anchors": [0, 0, 0, 0], "cmin": [0, 0], "cmax": [-1, -1]})
    assert "cmin=(0,0)" in ctrl_fmt and "cmax=(-1,-1)" in ctrl_fmt
    flr2_fmt = mod._format_stock_node({"name": "Floor", "type": "MeshInstance3D", "parent": ".", "layers": 1, "vr": [10.0, 0.0], "has_mesh": True, "psize": [8.0, 8.0], "pcoff": [0.4, 0.0, 0.0], "maabb": [-3.6, 0.0, -4.0, 8.0, 0.0, 8.0]})
    assert "vr=(10,0)" in flr2_fmt and "pcoff=(0.4,0,0)" in flr2_fmt and "maabb=((-3.6,0,-4),(8,0,8))" in flr2_fmt
    assert any(p == "Tag_50_s" for p, _ in mod._target_paths_for_scene("demo_2d/main.tscn", {"added_node": "Tag_50"}))

    # 8. Round-14 regressions: semicolon & UAX#31 Other_ID_Start, cache preservation, Master vol / reverb_defaults_ok,
    #    flags=0 rejected in stock branch, mat=custom, oversized override.cfg hashed instead of NONE
    assert mod._extract_gd_base("class_name Badge; extends Label\n") == "Label"
    assert mod._extract_gd_base("class_name \u2118Badge extends Label\n") == "Label"
    uproj3 = tmp_path / "uproj3"
    (uproj3 / ".godot").mkdir(parents=True)
    (uproj3 / "p.gd").write_text("class_name \u2118Badge\nextends RefCounted\n", encoding="utf-8")
    (uproj3 / ".godot/global_script_class_cache.cfg").write_text(
        'list=[{"base": &"RefCounted", "class": &"\u2118Badge", "path": "res://p.gd"}]\n', encoding="utf-8"
    )
    mod._write_global_class_cache(uproj3)
    assert '&"\u2118Badge"' in (uproj3 / ".godot/global_script_class_cache.cfg").read_text(encoding="utf-8")

    master_bad = [{"idx": 0, "name": "Master", "bypass": False, "mute": False, "solo": False, "vol_db": -80.0, "effects": []}, good_bus[0]]
    reverb_bad = [dict(good_bus[0], effects=[dict(good_bus[0]["effects"][0], reverb_defaults_ok=False)])]
    assert not mod._evaluate_bus_target(master_bad, "FX_11")
    assert not mod._evaluate_bus_target(reverb_bad, "FX_11")
    assert not mod._evaluate_signal_conn_ok(
        sub_root,
        "demo_2d/main.tscn",
        [{"source": "Box", "signal": "mouse_entered", "target": ".", "method": "_on_box_mouse_entered", "binds_count": 0, "unbinds": 0, "flags": 0}],
        "res://main.gd",
        rt_box_conns=[{"target_is_root": True, "method": "_on_box_mouse_entered", "binds_count": 0, "unbinds": 0, "flags": 34}],
    )
    mat_fmt = mod._format_stock_node({"name": "Sub", "type": "Label", "parent": "Box", "has_mat": True})
    assert "mat=custom" in mat_fmt
    ov_big = tmp_path / "ov_big"
    ov_big.mkdir()
    (ov_big / "override.cfg").write_bytes(b"; " + b"x" * 150_000)
    st_k, st_v = mod._sha256_file_bounded(ov_big, "override.cfg")
    assert st_k == "HASH" and len(st_v) == 16

    # 9. Audit preemptive regressions: indented TSCN property lines, ZIP EOCD entry-count mismatch, GLB JSON \n+space padding
    tscn_plain = '[gd_scene format=3]\n[node name="M" type="Node2D"]\nposition = Vector2(1, 2)\n'
    tscn_indent = '[gd_scene format=3]\n[node name="M" type="Node2D"]\n    position = Vector2(1, 2)\n'
    assert compare.compare_text(tscn_plain, tscn_indent, tscn=True)

    import zipfile as _zf

    z1, z2 = tmp_path / "z1.zip", tmp_path / "z2.zip"
    with _zf.ZipFile(z1, "w") as zf:
        zf.writestr("a.txt", b"hello")
        zf.writestr("b.txt", b"world")
    raw_z = bytearray(z1.read_bytes())
    eocd = raw_z.rfind(b"PK\x05\x06")
    struct.pack_into("<HH", raw_z, eocd + 8, 1, 1)
    z2.write_bytes(bytes(raw_z))
    assert compare.compare_zip(z1, z1)
    assert not compare.compare_zip(z1, z2)

    js = b'{"asset": {"version": "2.0"}}\n'
    js += b" " * (-len(js) % 4)
    glb_nl = tmp_path / "nl.glb"
    glb_nl.write_bytes(struct.pack("<4sIII4s", b"glTF", 2, 20 + len(js), len(js), b"JSON") + js)
    assert grade._validate_glb_container(glb_nl)

    # 10. Round-15 regressions: SpotLight3D/OmniLight3D attenuation in _STOCK_INSPECT_GD, BaseMaterial3D full dump,
    #     .tres stock-load fallback rejects binary smuggling, and cua_stage.sh --judge-bash-output matches standalone launchers
    assert "spot_angle_attenuation" in grade._STOCK_INSPECT_GD
    assert "spot_attenuation" in grade._STOCK_INSPECT_GD
    assert "omni_attenuation" in grade._STOCK_INSPECT_GD
    assert "GradientTexture1D" in grade._STOCK_INSPECT_GD
    bin_tres = tmp_path / "fake.tres"
    bin_tres.write_bytes(b"\x00\x01\x02not_text")
    assert not grade._tres_stock_equivalent(tmp_path / "fake_gold", bin_tres, bin_tres, bin_tres, rel_tol=1e-5, abs_tol=1e-9)

    import re as _re

    stage_txt = (TASK / "tests/cua/cua_stage.sh").read_text(encoding="utf-8")
    m_jbo = _re.search(r"--judge-bash-output\s+'([^']+)'", stage_txt)
    assert m_jbo is not None
    jbo_re = _re.compile(m_jbo.group(1))
    assert jbo_re.match("/cua/bin/inspect demo_2d/main.tscn")
    assert jbo_re.match("/cua/bin/run-submission demo_2d")
    assert jbo_re.match("/cua/bin/run-reference demo_3d")
    assert not jbo_re.match("/cua/bin/run-submission demo_2d; cat /cua/sub/demo_2d/main.tscn")
    assert not jbo_re.match("/cua/bin/inspect demo_2d/main.tscn | head -n 5")
    assert "LAUNCHER_STATUS: INFRA_PRECONDITION_FAILED" in stage_txt
    assert "LAUNCHER_STATUS: MISSING_DELIVERABLE" in stage_txt
    assert "LAUNCHER_STATUS: STARTUP_TIMEOUT" in stage_txt
    assert 'head -c 500 "$SUB_LOG"' not in stage_txt

    # 11. Round-16 regressions: disabled anim track & gradient fill in grade.py, pflip/ecol/lskip/vlines/nonlinear/auto playback in inspect.py
    assert "track_is_enabled" in grade._STOCK_INSPECT_GD
    assert "t.fill_from" in grade._STOCK_INSPECT_GD and "t.repeat" in grade._STOCK_INSPECT_GD
    assert "_STOCK_CANON_SAVE_GD" in dir(grade)
    flr_flip = mod._format_stock_node({"name": "Floor", "type": "MeshInstance3D", "parent": ".", "psize": [8.0, 8.0], "pflip": True})
    assert "pflip=true" in flr_flip
    box_dark = mod._format_stock_node({"name": "Box", "type": "ColorRect", "parent": ".", "color": [0.9, 0.3, 0.1, 1.0], "ecol": [0.0, 0.0, 0.0, 1.0]})
    assert "ecol=(0,0,0,1)" in box_dark
    lbl_skip = mod._format_stock_node({"name": "Sub", "type": "Label", "parent": "Box", "text": "Hi", "lskip": 1, "vlines": 0})
    assert "lskip=1" in lbl_skip and "vlines=0" in lbl_skip
    # Nonlinear transition & manual callback_mode_process rejected in _evaluate_anim_target
    tr_ease = [dict(base_tr[0], interp=1, update_mode=0, transitions=[1.0, 4.0, 1.0])]
    ap_ease = {"AnimRoot/AnimPlayer": {"slide_1": {"len": 2.0, "len_exact_2": True, "ap_active": True, "tracks": tr_ease, "sampled": ap_ok["AnimRoot/AnimPlayer"]["slide_1"]["sampled"]}}}
    assert not mod._evaluate_anim_target(ap_ease, "slide_1")[2]
    ap_manual = {"AnimRoot/AnimPlayer": {"slide_1": {"len": 2.0, "len_exact_2": True, "ap_active": True, "tracks": base_tr, "sampled": dict(ap_ok["AnimRoot/AnimPlayer"]["slide_1"]["sampled"], cb_proc=2)}}}
    assert not mod._evaluate_anim_target(ap_manual, "slide_1")[2]
    assert "strip_edges()" not in mod._CUA_STOCK_INSPECT_GD.split("func _resolve_res_path")[1].split("func _collect_state_conns")[0]

    # 12. Round-17 regressions: RSCC container tag in grade.py, top_level modulate stop, cast/cull/lclip/lpad, NaN bus vol, exact 1.0 transition
    assert "BIN_CONTAINER=" in (TASK / "tests/verifier/grade.py").read_text(encoding="utf-8")
    assert "if not ci.top_level:" in mod._CUA_STOCK_INSPECT_GD
    assert "box.mouse_entered.emit()" in mod._CUA_CHECK_RUNTIME_SIGNAL_GD
    assert "cull=1" in mod._format_stock_node({"name": "Floor", "type": "MeshInstance3D", "parent": ".", "cull": 1, "cast": 3})
    assert "cast=3" in mod._format_stock_node({"name": "ShaderBox", "type": "MeshInstance3D", "parent": ".", "cast": 3})
    assert "lclip=true" in mod._format_stock_node({"name": "Sub", "type": "Label", "parent": "Box", "text": "Hi", "lclip": True, "lpad": [199.0, 0.0]})
    nan_bus = [dict(good_bus[0], vol_db=float("nan"))]
    none_bus = [dict(good_bus[0], vol_db=None)]
    assert not mod._evaluate_bus_target(nan_bus, "FX_11")
    assert not mod._evaluate_bus_target(none_bus, "FX_11")
    tr_ulp = [dict(base_tr[0], interp=1, update_mode=0, transitions=[1.0, 0.9999999404, 1.0])]
    ap_ulp = {"AnimRoot/AnimPlayer": {"slide_1": {"len": 2.0, "len_exact_2": True, "ap_active": True, "tracks": tr_ulp, "sampled": ap_ok["AnimRoot/AnimPlayer"]["slide_1"]["sampled"]}}}
    assert not mod._evaluate_anim_target(ap_ulp, "slide_1")[2]

    # 13. Round-18 regressions: ZIP_BZIP2 rejection, emission dump, gtrans/caabb/mtrans/malpha/glyph/otxf, auto_max_err, saved_tree, scale_mode/cull_mask
    import zipfile as _zf

    z_def = tmp_path / "r18_def.zip"
    z_bz2 = tmp_path / "r18_bz2.zip"
    with _zf.ZipFile(z_def, "w", compression=_zf.ZIP_DEFLATED) as zf:
        zf.writestr("data.bin", b"A" * 1900)
    with _zf.ZipFile(z_bz2, "w", compression=_zf.ZIP_BZIP2) as zf:
        zf.writestr("data.bin", b"A" * 1900)
    assert compare.compare_zip(z_def, z_def)
    assert not compare.compare_zip(z_def, z_bz2)
    assert "_STOCK_ZIP_VERIFY_GD" in dir(grade)
    assert "emission_enabled" in grade._STOCK_INSPECT_GD
    flr_fmt = mod._format_stock_node({"name": "Floor", "type": "MeshInstance3D", "parent": ".", "cast": 1, "gtrans": 0.0, "caabb_empty": True, "cull": 0, "mtrans": 1, "malpha": 0.0})
    assert "gtrans=0" in flr_fmt and "caabb=empty" in flr_fmt and "mtrans=1" in flr_fmt and "malpha=0" in flr_fmt
    box_otxf = mod._format_stock_node({"name": "Box", "type": "ColorRect", "parent": ".", "off": [40, 40, 160, 120], "size": [120, 80], "gpos": [40, 40], "anchors": [0, 0, 0, 0], "otxf": "active(sc=(0.00,1.00))"})
    assert "otxf=active(sc=(0.00,1.00))" in box_otxf
    lbl_col = mod._format_stock_node({"name": "Sub", "type": "Label", "parent": "Box", "text": "Hi", "glyph_ok": False})
    assert "glyph=collapsed" in lbl_col
    assert "is_blocking_signals()" in mod._CUA_CHECK_RUNTIME_SIGNAL_GD
    assert "canvas_cull_mask" in mod._CUA_CHECK_PCK_SCENE_GD
    assert "get_final_transform" in mod._CUA_CHECK_PCK_SCENE_GD and "_diff_stats" in mod._CUA_CHECK_PCK_SCENE_GD
    assert "is_finite(c1.r)" in mod._CUA_STOCK_INSPECT_GD
    ap_drift = {
        "AnimRoot/AnimPlayer": {
            "slide_1": {
                "len": 2.0,
                "len_exact_2": True,
                "ap_active": True,
                "tracks": base_tr,
                "sampled": dict(
                    ap_ok["AnimRoot/AnimPlayer"]["slide_1"]["sampled"],
                    cb_proc=1,
                    auto_reached_15=True,
                    auto_ticks=88,
                    auto_max_err=180.0,
                    auto_pts={
                        "15": {"cur": 0.25, "pos": [100.0, 60.0]},
                        "30": {"cur": 0.5, "pos": [160.0, 60.0]},
                        "60": {"cur": 1.0, "pos": [280.0, 60.0]},
                        "90": {"cur": 1.5, "pos": [200.0, 60.0]},
                    },
                ),
            }
        }
    }
    assert not mod._evaluate_anim_target(ap_drift, "slide_1")[2]

    # 14. Round-19 regressions: empty ZIP entry guard, embedded GDScript neutralization, fdraw/sdraw, rt_ok
    assert "if not raw.is_empty():" in grade._STOCK_ZIP_VERIFY_GD
    assert "use_display: bool = False" in (TASK / "tests/verifier/grade.py").read_text(encoding="utf-8")
    emb_tscn = (
        '[gd_scene format=3]\n'
        '[sub_resource type="GDScript" id="G1"]\n'
        'script/source = "extends Label\\nfunc _ready():\\n\\tqueue_free()\\n"\n'
        '[node name="L" type="Label"]\nscript = SubResource("G1")\n'
    )
    neut = mod._neutralize_embedded_gdscript(emb_tscn)
    assert "queue_free" not in neut and 'script/source = "extends Label\\n"' in neut
    assert "fdraw=true" in mod._format_stock_node({"name": "Floor", "type": "MeshInstance3D", "parent": ".", "fdraw": True})
    assert "sdraw=false" in mod._format_stock_node({"name": "ShaderBox", "type": "MeshInstance3D", "parent": ".", "sdraw": False})
    assert not mod._is_script_error_line("ERROR: Cannot get class 'MissingRect'.")
    assert not mod._is_script_error_line("ERROR: Failed loading resource: res://alt_scenX.res.")
    assert mod._is_script_error_line("ERROR: Failed loading resource: res://bad.gd.")
    assert mod._is_script_error_line("SCRIPT ERROR: Invalid call.")
    ap_rt_bad = {
        "AnimRoot/AnimPlayer": {
            "slide_1": {
                "len": 2.0,
                "len_exact_2": True,
                "ap_active": True,
                "tracks": base_tr,
                "sampled": dict(
                    ap_ok["AnimRoot/AnimPlayer"]["slide_1"]["sampled"],
                    cb_proc=1,
                    rt_ok=False,
                    auto_reached_15=True,
                    auto_ticks=88,
                    auto_max_err=0.0,
                    auto_pts={
                        "15": {"cur": 0.25, "pos": [100.0, 60.0]},
                        "30": {"cur": 0.5, "pos": [160.0, 60.0]},
                        "60": {"cur": 1.0, "pos": [280.0, 60.0]},
                        "90": {"cur": 1.5, "pos": [200.0, 60.0]},
                    },
                ),
            }
        }
    }
    assert not mod._evaluate_anim_target(ap_rt_bad, "slide_1")[2]

    # 15. Round-20 regressions: spaced embedded GDScript, in-memory binary neutralization, cdraw, autoload observer, physical script remap guard, runtime_scene_replacement case
    emb_spaced = (
        '[gd_scene format=3]\n'
        '[sub_resource type = "GDScript" id="G1"]\n'
        'script/source = "extends Label\\nfunc _notification(w):\\n\\tpass\\n"\n'
    )
    neut_sp = mod._neutralize_embedded_gdscript(emb_spaced)
    assert "_notification" not in neut_sp and 'script/source = "extends Label\\n"' in neut_sp
    assert "_neutralize_state_scripts" in mod._CUA_STOCK_INSPECT_GD
    assert "cdraw=true" in mod._format_stock_node({"name": "Cube", "type": "MeshInstance3D", "parent": ".", "cdraw": True})
    assert "SHADER_RT_OK:" in mod._CUA_CHECK_SHADER_RT_GD
    assert "TITLE_SCRIPT_RT:" in mod._CUA_CHECK_SCENE_SCRIPTS_GD
    assert "_stock_verify_physical_target" in (TASK / "tests/cua/inspect.py").read_text(encoding="utf-8")
    assert "speed_scale" in mod._CUA_CHECK_ANIM_RT_GD
    al_dir = tmp_path / "al_proj"
    al_dir.mkdir()
    (al_dir / "project.godot").write_text('config_version=5\n[autoload]\nInit="*res://init.gd"\n[application]\nconfig/name="X"\n')
    mod._inject_observer_autoload(al_dir, "_CuaObs", "res://_obs.gd")
    al_txt = (al_dir / "project.godot").read_text(encoding="utf-8")
    assert al_txt.index('Init="*res://init.gd"') < al_txt.index('_CuaObs="*res://_obs.gd"') < al_txt.index("[application]")
    cases_data = json.loads((TASK / "tests/data/cases/cases.json").read_text(encoding="utf-8"))["cases"]
    assert any(c.get("id") == "scene/runtime_scene_replacement" for c in cases_data)

    # 16. Round-21 regressions: AUD-XML-ENCODING, live Vulkan X11 cases, signal/Timer neutralization, CanvasModulate, remap guards, PCK opacity/epsilon
    xml_ok = tmp_path / "doc_ok.xml"
    xml_bad_enc = tmp_path / "doc_bad_enc.xml"
    xml_ok.write_bytes(b'<?xml version="1.0" encoding="UTF-8" ?>\n<class name="Node"/>\n')
    xml_bad_enc.write_bytes(b'<?xml version="1.0" encoding="UTF-16" ?>\n<class name="Node"/>\n')
    assert compare.compare_xml(xml_ok, xml_ok)
    assert not compare.compare_xml(xml_ok, xml_bad_enc)
    assert any(c.get("id") == "render_vulkan/live_window_forward_plus" for c in cases_data)
    assert any(c.get("id") == "render_vulkan/live_window_mobile" for c in cases_data)
    assert "_disable_runtime_mutators" in mod._CUA_STOCK_INSPECT_GD
    assert "_collect_canvas_modulate" in mod._CUA_STOCK_INSPECT_GD
    assert "TRANSLATION_REMAPPED" in mod._CUA_STOCK_INSPECT_GD
    assert "bg_bleed" in mod._CUA_CHECK_PCK_SCENE_GD
    assert "grow(0.01)" in mod._CUA_CHECK_PCK_SCENE_GD
    assert "ALTMAIN_TARGET_SUB:" in (TASK / "tests/cua/inspect.py").read_text(encoding="utf-8")


def test_r22_audit_nav_and_cua_regressions(tmp_path: Path) -> None:
    """Verify Round-22 fixes: build EOF wait, XML unsupported codec, synchronized nav cases, and CUA inspector hardening."""
    # 1. AUD-BUILD-PIPE-EOF: no short 10s post-EOF timeout in test_build.py
    build_src = (TASK / "tests/verifier/checks/test_build.py").read_text(encoding="utf-8")
    assert "proc.wait(timeout=10)" not in build_src
    assert "rc = proc.wait(timeout=eff_build_timeout)" in build_src

    # 2. AUD-XML-UNSUPPORTED-CODEC: compare_xml catches LookupError and ValueError cleanly (never aborts)
    from verifier.compare import compare_xml

    good_xml = tmp_path / "good.xml"
    bad_bom = tmp_path / "bad_bom.xml"
    bad_sjis = tmp_path / "bad_sjis.xml"
    good_xml.write_bytes(b'<?xml version="1.0" encoding="UTF-8" ?><class name="Foo"/>\n')
    bad_bom.write_bytes(b'<?xml version="1.0" encoding="UTF8-BOM" ?><class name="Foo"/>\n')
    bad_sjis.write_bytes(b'<?xml version="1.0" encoding="Shift_JIS" ?><class name="Foo"/>\n')
    assert compare_xml(good_xml, good_xml) is True
    assert compare_xml(good_xml, bad_bom) is False
    assert compare_xml(good_xml, bad_sjis) is False

    # 3. Navigation cases 498 & 539: synchronized map_get_iteration_id polling + require_stdout guards
    import json

    cases_data = json.loads((TASK / "tests/data/cases/cases.json").read_text(encoding="utf-8"))["cases"]
    by_id = {c["id"]: c for c in cases_data}
    c498 = by_id["nav_csg_mesh/navigation_2d_and_3d"]
    c539 = by_id["nav_csg_mesh/gridmap_nav3d_baking_obstacles"]
    c498_src = "\n".join(c498["files"].values())
    c539_src = "\n".join(c539["files"].values())
    assert "map_get_iteration_id" in c498_src
    assert "OS.delay_msec" in c498_src
    assert any("nav2d:2" in s for s in c498["require_stdout"])
    assert any("nav3d:2" in s for s in c498["require_stdout"])
    assert "--quit" not in c539["args"]
    assert "map_get_iteration_id" in c539_src
    assert "NAV_DETOUR_OK" in c539["require_stdout"]

    # 4. CUA inspector R22 checks
    import importlib.util

    spec = importlib.util.spec_from_file_location("cua_inspect_r22", TASK / "tests/cua/inspect.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    insp_src = (TASK / "tests/cua/inspect.py").read_text(encoding="utf-8")
    assert "RemoteTransform3D" in mod._CUA_STOCK_INSPECT_GD
    assert "get_canvas() == target_canvas" in mod._CUA_STOCK_INSPECT_GD
    assert "distance_fade_mode" in mod._CUA_STOCK_INSPECT_GD
    assert "_pending_pre_entry_xform" in mod._CUA_STOCK_INSPECT_GD
    assert "ref_cube_px" in mod._CUA_STOCK_INSPECT_GD
    assert "floor_far_px" in mod._CUA_STOCK_INSPECT_GD
    assert "CUA_BUS_LOAD_BEGIN" in mod._CUA_STOCK_INSPECT_GD
    assert "_has_translation_remap" in mod._CUA_STOCK_INSPECT_GD
    assert "sc_empty" in mod._CUA_STOCK_INSPECT_GD
    assert 'kind == "canary"' in mod._CUA_STOCK_INSPECT_GD
    assert "_stock_verify_physical_target" in insp_src
    assert "CUA_ANIM_MODE" in mod._CUA_CHECK_ANIM_RT_GD
    assert "CUA_SIG_BEGIN" in mod._CUA_CHECK_RUNTIME_SIGNAL_GD
    assert "CUA_SH_SCENE" in mod._CUA_CHECK_SHADER_RT_GD
    assert "_has_sh_translation_remap" in mod._CUA_CHECK_SHADER_RT_GD
    assert "CUA_WANT_TITLE" in mod._CUA_CHECK_PCK_SCENE_GD
    assert "_compare_title_alpha_masks" in mod._CUA_CHECK_PCK_SCENE_GD
    assert "_freeze_subtree" in mod._CUA_CHECK_PCK_SCENE_GD
    assert "bg_bleed <= 0.015" in mod._CUA_CHECK_PCK_SCENE_GD
    assert 'for mode in ("seek", "advance", "auto"):' in insp_src
    assert 'include_dot_godot=(kind in ("import_cfg", "bus", "project", "tscn"))' in insp_src
    # ALTMAIN_TARGET_SUB must be printed BEFORE SCENE_TREE_PATHS_SUB
    assert insp_src.index("ALTMAIN_TARGET_SUB:") < insp_src.index("SCENE_TREE_PATHS_SUB:")


def test_r23_audit_and_cua_regressions(tmp_path: Path) -> None:
    """Verify Round-23 fixes: GCPF compression framing/mode, glTF asset.version=='2.0', and CUA hardening."""
    import importlib.util
    import json
    import struct

    from verifier import grade

    # 1. AUD-COMPRESSION-MODE: _validate_gcpf_framing enforces opening/closing GCPF, mode word, and block bounds
    payload = b"ABCD"
    good_gcpf = b"GCPF" + struct.pack("<IIII", 2, 4096, 10, len(payload)) + payload + b"GCPF"
    p_good = tmp_path / "good.bin"
    p_good.write_bytes(good_gcpf)
    assert grade._validate_gcpf_framing(p_good, 2) is True
    assert grade._validate_gcpf_framing(p_good, 0) is False  # wrong codec mode
    p_nofoot = tmp_path / "nofoot.bin"
    p_nofoot.write_bytes(good_gcpf[:-4])
    assert grade._validate_gcpf_framing(p_nofoot, 2) is False  # missing closing GCPF
    p_badlen = tmp_path / "badlen.bin"
    p_badlen.write_bytes(good_gcpf + b"X")
    assert grade._validate_gcpf_framing(p_badlen, 2) is False  # trailing bytes

    # 2. AUD-GLTF-ASSET-VERSION: exact string "2.0" required in both .gltf and .glb
    def _make_glb(obj: dict) -> bytes:
        jb = json.dumps(obj).encode("utf-8")
        pad = (-len(jb)) % 4
        jb_p = jb + b" " * pad
        return b"glTF" + struct.pack("<II", 2, 12 + 8 + len(jb_p)) + struct.pack("<II", len(jb_p), 0x4E4F534A) + jb_p

    for bad_ver in (2.0, "", "1.0", None):
        obj = {"asset": {"version": bad_ver}}
        p_gltf = tmp_path / f"bad_{type(bad_ver).__name__}.gltf"
        p_glb = tmp_path / f"bad_{type(bad_ver).__name__}.glb"
        p_gltf.write_text(json.dumps(obj), encoding="utf-8")
        p_glb.write_bytes(_make_glb(obj))
        assert grade._validate_gltf_json_file(p_gltf) is False
        assert grade._validate_glb_container(p_glb) is False
    ok_obj = {"asset": {"version": "2.0"}}
    p_gltf_ok = tmp_path / "ok.gltf"
    p_glb_ok = tmp_path / "ok.glb"
    p_gltf_ok.write_text(json.dumps(ok_obj), encoding="utf-8")
    p_glb_ok.write_bytes(_make_glb(ok_obj))
    assert grade._validate_gltf_json_file(p_gltf_ok) is True
    assert grade._validate_glb_container(p_glb_ok) is True

    # 3. CUA inspector R23 checks
    spec = importlib.util.spec_from_file_location("cua_inspect_r23", TASK / "tests/cua/inspect.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    insp_src = (TASK / "tests/cua/inspect.py").read_text(encoding="utf-8")
    assert "_find_first_canvas_modulate" in mod._CUA_STOCK_INSPECT_GD
    assert "_cube_interior_coverage" in mod._CUA_STOCK_INSPECT_GD
    assert "_floor_opacity_bleed" in mod._CUA_STOCK_INSPECT_GD
    assert "proximity_fade_enabled" in mod._CUA_STOCK_INSPECT_GD
    assert "AUTO_TRANSLATE_MODE_DISABLED" in mod._CUA_STOCK_INSPECT_GD
    assert "_remap_list_active" in mod._CUA_STOCK_INSPECT_GD
    assert "vt.determinant() <= 1e-3" in mod._CUA_STOCK_INSPECT_GD
    assert "CUA_TSCN_LOAD_BEGIN" in mod._CUA_STOCK_INSPECT_GD
    assert "CUA_GDMETA_BEGIN" in mod._CUA_CHECK_SIGNAL_GD
    assert "_collect_effective_scene_scripts" in mod._CUA_CHECK_SCENE_SCRIPTS_GD
    assert "[0.25, 0.5, 0.75, 1.0, 1.25, 1.5]" in mod._CUA_CHECK_ANIM_RT_GD
    assert "CUA_SH_BEGIN" in mod._CUA_CHECK_SHADER_RT_GD
    assert "_probe_active_custom_override" in insp_src
    assert insp_src.index("ADDED_NODE_TARGET_SUB:") < insp_src.index("SCENE_TREE_PATHS_SUB:")


def test_r24_gltf_bounds_uri_opengl3_and_cua_regressions(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Verify Round-24 fixes for all 16 Round-23 must_fix items."""
    import importlib.util
    import json
    import struct

    from verifier import grade

    # 1. AUD-GLTF-POSITION-BOUNDS: valid vs missing vs zeroed vs wrong bounds on both .gltf and .glb
    verts = struct.pack("<9f", -1.0, 0.0, 2.0, 3.5, 4.0, -0.5, 0.0, -2.0, 1.0)
    verts_padded = verts + b"\x00" * ((-len(verts)) % 4)

    def _mk_gltf_obj(pos_min: list[float] | None, pos_max: list[float] | None, buf_uri: str | None) -> dict:
        acc: dict = {"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"}
        if pos_min is not None:
            acc["min"] = pos_min
        if pos_max is not None:
            acc["max"] = pos_max
        buf: dict = {"byteLength": len(verts)}
        if buf_uri is not None:
            buf["uri"] = buf_uri
        return {
            "asset": {"version": "2.0"},
            "buffers": [buf],
            "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": len(verts)}],
            "accessors": [acc],
            "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
        }

    def _mk_glb(obj: dict, bin_bytes: bytes) -> bytes:
        jb = json.dumps(obj).encode("utf-8")
        jb_p = jb + b" " * ((-len(jb)) % 4)
        bb_p = bin_bytes + b"\x00" * ((-len(bin_bytes)) % 4)
        total = 12 + 8 + len(jb_p) + 8 + len(bb_p)
        return (
            b"glTF"
            + struct.pack("<II", 2, total)
            + struct.pack("<II", len(jb_p), 0x4E4F534A)
            + jb_p
            + struct.pack("<II", len(bb_p), 0x004E4942)
            + bb_p
        )

    (tmp_path / "mesh_0.bin").write_bytes(verts)
    g_ok = tmp_path / "ok.gltf"
    g_ok.write_text(json.dumps(_mk_gltf_obj([-1.0, -2.0, -0.5], [3.5, 4.0, 2.0], "mesh_0.bin")))
    assert grade._validate_gltf_json_file(g_ok) is True
    glb_ok = tmp_path / "ok.glb"
    glb_ok.write_bytes(_mk_glb(_mk_gltf_obj([-1.0, -2.0, -0.5], [3.5, 4.0, 2.0], None), verts_padded))
    assert grade._validate_glb_container(glb_ok) is True

    for tag, mn, mx in (
        ("missing", None, None),
        ("zeroed", [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]),
        ("wrong", [-1.0, -2.0, -0.5], [1.0, 4.0, 2.0]),
    ):
        gf = tmp_path / f"{tag}.gltf"
        gf.write_text(json.dumps(_mk_gltf_obj(mn, mx, "mesh_0.bin")))
        assert grade._validate_gltf_json_file(gf) is False
        gb = tmp_path / f"{tag}.glb"
        gb.write_bytes(_mk_glb(_mk_gltf_obj(mn, mx, None), verts_padded))
        assert grade._validate_glb_container(gb) is False

    # 2. AUD-GLTF-URI-DECODING: percent-encoded unreserved chars and spaces decode to real companion paths
    (tmp_path / "sub_text0.bin").write_bytes(verts)
    (tmp_path / "sub text0.bin").write_bytes(verts)
    for enc_uri, expected_rel in (
        ("sub%5Ftext0.bin", "sub_text0.bin"),
        ("sub_text0%2Ebin", "sub_text0.bin"),
        ("sub%20text0.bin", "sub text0.bin"),
    ):
        assert grade._decode_local_gltf_uri(enc_uri, Path(".")) == expected_rel
        gf_enc = tmp_path / f"enc_{expected_rel}.gltf"
        gf_enc.write_text(json.dumps(_mk_gltf_obj([-1.0, -2.0, -0.5], [3.5, 4.0, 2.0], enc_uri)))
        assert grade._gltf_companion_uris(gf_enc, gf_enc.name) == {expected_rel}
        assert grade._validate_gltf_json_file(gf_enc) is True
    assert grade._decode_local_gltf_uri("../escape.bin", Path(".")) is None
    assert grade._decode_local_gltf_uri("%2e%2e/escape.bin", Path(".")) is None
    assert grade._decode_local_gltf_uri("data:application/octet-stream;base64,AAAA", Path(".")) is None

    # 3. render/live-opengl3-game: two-state live OpenGL3 X11 case present in manifest
    cases_data = json.loads((TASK / "tests/data/cases/cases.json").read_text(encoding="utf-8"))["cases"]
    by_id = {c["id"]: c for c in cases_data}
    assert "render_3d/live_window_opengl3" in by_id
    c_gl3 = by_id["render_3d/live_window_opengl3"]
    assert c_gl3["mode"] == "game_x11"
    assert "opengl3" in c_gl3["args"] and "gl_compatibility" in c_gl3["args"]
    assert c_gl3["require_distinct_captures"] == ["x11://live_state1.png", "x11://live_state2.png"]

    # 4. CUA inspect.py Round-24 checks
    spec = importlib.util.spec_from_file_location("cua_inspect_r24", TASK / "tests/cua/inspect.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    insp_src = (TASK / "tests/cua/inspect.py").read_text(encoding="utf-8")

    # 4a. TranslationServer.compare_locales in both shader/scene remap helpers
    assert "TranslationServer.compare_locales(" in mod._CUA_STOCK_INSPECT_GD
    assert "TranslationServer.compare_locales(" in mod._CUA_CHECK_SHADER_RT_GD

    # 4b. Cube far distance 18.0 + resolution-independent Floor thresholds
    assert "cdir * 18.0" in mod._CUA_STOCK_INSPECT_GD
    assert "ref_cube_far_px" in mod._CUA_STOCK_INSPECT_GD
    assert "cube_far_px" in mod._CUA_STOCK_INSPECT_GD
    assert "vp_area" in mod._CUA_STOCK_INSPECT_GD

    # 4c. Signal runtime observer uses autoload (preserves project main_loop_type)
    assert "extends Node" in mod._CUA_CHECK_RUNTIME_SIGNAL_GD
    assert "_inject_observer_autoload(proj, \"_CuaSigObs\"" in insp_src

    # 4d. PCK scene check disconnects process_frame/physics_frame and checks full core opacity & footprint
    assert '"process_frame", "physics_frame"' in mod._CUA_CHECK_PCK_SCENE_GD
    assert "core_ratio >= 0.95" in mod._CUA_CHECK_PCK_SCENE_GD
    assert "_make_matching_empty_stylebox" in mod._CUA_CHECK_PCK_SCENE_GD

    # 4e. Physics-clock animation evaluation accepts 120 Hz and 20 Hz, rejects slow/bad
    base_tr = [
        {
            "path": "Mover:position",
            "type": 0,
            "interp": 1,
            "update_mode": 0,
            "transitions": [1.0, 1.0, 1.0],
            "enabled": True,
            "resolves_direct_mover": True,
            "times": [0.0, 1.0, 1.5],
            "vals": [[40.0, 60.0], [280.0, 60.0], [200.0, 60.0]],
            "vtypes": ["Vector2", "Vector2", "Vector2"],
        }
    ]
    base_smp = {
        "s025": [100.0, 60.0],
        "s05": [160.0, 60.0],
        "s075": [220.0, 60.0],
        "s1": [280.0, 60.0],
        "s125": [240.0, 60.0],
        "s15": [200.0, 60.0],
        "p025": [100.0, 60.0],
        "p05": [160.0, 60.0],
        "p075": [220.0, 60.0],
        "p1": [280.0, 60.0],
        "p125": [240.0, 60.0],
        "p15": [200.0, 60.0],
        "cur10": 1.0,
        "cur15": 1.5,
        "cb_proc": 0,
        "can_proc": True,
        "auto_reached_15": True,
        "rt_ok": True,
        "auto_max_err": 0.0,
        "auto_pts": {
            "15": {"cur": 0.25, "pos": [100.0, 60.0]},
            "30": {"cur": 0.50, "pos": [160.0, 60.0]},
            "45": {"cur": 0.75, "pos": [220.0, 60.0]},
            "60": {"cur": 1.00, "pos": [280.0, 60.0]},
            "75": {"cur": 1.25, "pos": [240.0, 60.0]},
            "90": {"cur": 1.50, "pos": [200.0, 60.0]},
        },
    }
    for hz_v, tks_v, expect_ok in ((120.0, 180, True), (20.0, 30, True), (20.0, 10, False)):
        ap_case = {
            "AnimRoot/AnimPlayer": {
                "slide_1": {
                    "len": 2.0,
                    "len_exact_2": True,
                    "ap_active": True,
                    "tracks": base_tr,
                    "sampled": dict(base_smp, auto_hz=hz_v, auto_ticks=tks_v),
                }
            }
        }
        assert mod._evaluate_anim_target(ap_case, "slide_1")[2] is expect_ok

    # 4f. BOX_TARGET_SUB & TITLE_TARGET_SUB with text appear before SCENE_TREE_PATHS_SUB & survive 4000-char judge clip
    assert insp_src.index("BOX_TARGET_SUB:") < insp_src.index("SCENE_TREE_PATHS_SUB:")
    assert insp_src.index("TITLE_TARGET_SUB:") < insp_src.index("SCENE_TREE_PATHS_SUB:")
    assert insp_src.index("SCENE_DEPS_CLEAN_SUB:") < insp_src.index("BOX_TARGET_SUB:")

    # 4g. Relative import product digest resolves safely and rejects traversal
    sub_root = tmp_path / "sub_imp"
    (sub_root / "demo_imp" / ".godot" / "imported").mkdir(parents=True)
    prod_file = sub_root / "demo_imp" / ".godot" / "imported" / "swatch.ctex"
    prod_file.write_bytes(b"GST2testpayload")
    monkeypatch.setattr(mod, "GOLD_BIN", tmp_path / "missing_godot")
    monkeypatch.setattr(
        mod,
        "_stock_inspect_cua",
        lambda *_a, **_kw: {
            "probe_ok": True,
            "ok": True,
            "importer": "texture",
            "mipmaps_param_typed": True,
            "mipmaps_param": False,
            "product_loadable": True,
            "product_is_ctex": True,
            "product_mipmaps": False,
            "product_content_ok": True,
            "effective_product_path": ".godot/imported/swatch.ctex",
        },
    )
    info_rel = mod._analyze_side(sub_root, "demo_imp/swatch.png.import", b"x", "x", {}, None)
    assert len(str(info_rel["import_product_sha256"])) == 16 and info_rel["import_product_sha256"] != "MISSING"
    monkeypatch.setattr(
        mod,
        "_stock_inspect_cua",
        lambda *_a, **_kw: {
            "probe_ok": True,
            "ok": True,
            "importer": "texture",
            "mipmaps_param_typed": True,
            "mipmaps_param": False,
            "product_loadable": True,
            "product_is_ctex": True,
            "product_mipmaps": False,
            "product_content_ok": True,
            "effective_product_path": "../outside.ctex",
        },
    )
    info_trav = mod._analyze_side(sub_root, "demo_imp/swatch.png.import", b"x", "x", {}, None)
    assert info_trav["import_product_sha256"] == "MISSING"
    # 4h. Equivalent Godot path spellings (backslashes and safe in-project '..') resolve to the same real digest
    for eq_path in (
        ".godot\\imported\\swatch.ctex",
        "res://.godot/editor/../imported/swatch.ctex",
        "res://.godot\\editor\\..\\imported\\swatch.ctex",
    ):
        monkeypatch.setattr(
            mod,
            "_stock_inspect_cua",
            lambda *_a, _p=eq_path, **_kw: {
                "probe_ok": True,
                "ok": True,
                "importer": "texture",
                "mipmaps_param_typed": True,
                "mipmaps_param": False,
                "product_loadable": True,
                "product_is_ctex": True,
                "product_mipmaps": False,
                "product_content_ok": True,
                "effective_product_path": _p,
            },
        )
        info_eq = mod._analyze_side(sub_root, "demo_imp/swatch.png.import", b"x", "x", {}, None)
        assert info_eq["import_product_sha256"] == info_rel["import_product_sha256"]
    assert mod._normalize_project_res_path("res://.godot/../../outside.ctex") is None
    assert "all_bands_ok" in mod._CUA_CHECK_PCK_SCENE_GD
    assert "_box_exact_coverage" in mod._CUA_CHECK_PCK_SCENE_GD
    assert "cube_std_ok" in mod._CUA_STOCK_INSPECT_GD
    _ = capsys.readouterr()


def test_r26_audit_coverage_and_cua_regressions(tmp_path: Path) -> None:
    """Verify Round-26 fixes for all 10 Round-25 must_fix items."""
    import importlib.util
    import json
    import struct

    from verifier import grade

    verts = struct.pack("<9f", -1.0, 0.0, 2.0, 3.5, 4.0, -0.5, 0.0, -2.0, 1.0)
    tangs_ok = struct.pack("<12f", 1.0, 0.0, 0.0, 1.0, 0.0, 1.0, 0.0, -1.0, 0.0, 0.0, 1.0, 1.0)
    tangs_zero_w = struct.pack("<12f", 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0)
    tangs_zero_vec = struct.pack("<12f", *([0.0] * 12))

    def _mk_glb(obj: dict, bin_bytes: bytes | None) -> bytes:
        jb = json.dumps(obj).encode("utf-8")
        jb_p = jb + b" " * ((-len(jb)) % 4)
        chunks = struct.pack("<II", len(jb_p), 0x4E4F534A) + jb_p
        if bin_bytes is not None:
            bb_p = bin_bytes + b"\x00" * ((-len(bin_bytes)) % 4)
            chunks += struct.pack("<II", len(bb_p), 0x004E4942) + bb_p
        return b"glTF" + struct.pack("<II", 2, 12 + len(chunks)) + chunks

    def _base_obj(buf_len: int | None, with_tangent: bool = True) -> dict:
        buf: dict = {}
        if buf_len is not None:
            buf["byteLength"] = buf_len
        bvs = [{"buffer": 0, "byteOffset": 0, "byteLength": len(verts)}]
        accs = [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": 3,
                "type": "VEC3",
                "min": [-1.0, -2.0, -0.5],
                "max": [3.5, 4.0, 2.0],
            }
        ]
        attrs = {"POSITION": 0}
        if with_tangent:
            bvs.append({"buffer": 0, "byteOffset": len(verts), "byteLength": len(tangs_ok)})
            accs.append({"bufferView": 1, "componentType": 5126, "count": 3, "type": "VEC4"})
            attrs["TANGENT"] = 1
        return {
            "asset": {"version": "2.0"},
            "buffers": [buf],
            "bufferViews": bvs,
            "accessors": accs,
            "meshes": [{"primitives": [{"attributes": attrs}]}],
        }

    # 1. AUD-GLB-BUFFER-BYTELENGTH: valid passes; missing or zero byteLength fails; wrong BIN chunk length fails
    full_bin = verts + tangs_ok
    p_ok = tmp_path / "ok.glb"
    p_ok.write_bytes(_mk_glb(_base_obj(len(full_bin)), full_bin))
    assert grade._validate_glb_container(p_ok) is True
    for bad_bl in (None, 0, -4, len(full_bin) + 12):
        p_bad = tmp_path / f"bad_bl_{bad_bl}.glb"
        p_bad.write_bytes(_mk_glb(_base_obj(bad_bl), full_bin))
        assert grade._validate_glb_container(p_bad) is False

    # 2. AUD-GLTF-SPARSE-PARSER-CRASH: malformed sparse metadata returns False cleanly (never raises TypeError)
    obj_sp = _base_obj(len(full_bin))
    obj_sp["accessors"][0]["sparse"] = {
        "count": 1,
        "indices": {"bufferView": 0, "componentType": 5123, "byteOffset": None},
        "values": {"bufferView": 1},
    }
    p_sp = tmp_path / "bad_sparse.glb"
    p_sp.write_bytes(_mk_glb(obj_sp, full_bin))
    assert grade._validate_glb_container(p_sp) is False

    # 3. AUD-GLTF-TANGENT-HANDEDNESS: zero W and zero vector rejected
    for tag, tb in (("zero_w", tangs_zero_w), ("zero_vec", tangs_zero_vec)):
        pt = tmp_path / f"tang_{tag}.glb"
        pt.write_bytes(_mk_glb(_base_obj(len(verts) + len(tb)), verts + tb))
        assert grade._validate_glb_container(pt) is False

    # 4. AUD-RSRC-TRUNCATED-FOOTER: closing RSRC required, zeroed/truncated trailer rejected
    good_rsrc = b"RSRC" + struct.pack("<IIIII", 0, 0, 4, 8, 5) + b"\x00" * 16 + b"RSRC"
    p_r_ok = tmp_path / "ok.res"
    p_r_ok.write_bytes(good_rsrc)
    assert grade._validate_rsrc_container(p_r_ok) is True
    p_r_trunc = tmp_path / "trunc.res"
    p_r_trunc.write_bytes(good_rsrc[:-4])
    assert grade._validate_rsrc_container(p_r_trunc) is False
    p_r_zero = tmp_path / "zero.res"
    p_r_zero.write_bytes(good_rsrc[:-4] + b"\x00\x00\x00\x00")
    assert grade._validate_rsrc_container(p_r_zero) is False

    # 5 & 6. Coverage cases: audio_dsp/headless_audio_mix & cli/direct_scene_*
    cases_data = json.loads((TASK / "tests/data/cases/cases.json").read_text(encoding="utf-8"))["cases"]
    by_id = {c["id"]: c for c in cases_data}
    assert "audio_dsp/headless_audio_mix" in by_id
    for cid in (
        "cli/direct_scene_default",
        "cli/direct_scene_flag",
        "cli/direct_scene_positional",
        "cli/direct_scene_missing",
    ):
        assert cid in by_id

    # 7. cua01 7th checkpoint cua01_2d_unselected present
    t01 = (TASK / "tests/cua/sessions/01_editor_layout_2d.toml").read_text(encoding="utf-8")
    assert "cua01_2d_unselected" in t01 and "seven checkpoints" in t01

    # 8, 9, 10. inspect.py checks (shading_mode/seed RGB, pre-custom selector only, 4/8/12 Hz physics ticks)
    spec = importlib.util.spec_from_file_location("cua_inspect_r26", TASK / "tests/cua/inspect.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert "SHADING_MODE_PER_PIXEL" in mod._CUA_STOCK_INSPECT_GD
    assert "CUA_SEED_CUBE_RGB" in mod._CUA_STOCK_INSPECT_GD
    assert "if not custom_ov_paths.has(eff_rp):" not in mod._CUA_STOCK_INSPECT_GD

    base_tr = [
        {
            "path": "Mover:position",
            "type": 0,
            "interp": 1,
            "update_mode": 0,
            "transitions": [1.0, 1.0, 1.0],
            "enabled": True,
            "resolves_direct_mover": True,
            "times": [0.0, 1.0, 1.5],
            "vals": [[40.0, 60.0], [280.0, 60.0], [200.0, 60.0]],
            "vtypes": ["Vector2", "Vector2", "Vector2"],
        }
    ]
    base_smp = {
        "s025": [100.0, 60.0],
        "s05": [160.0, 60.0],
        "s075": [220.0, 60.0],
        "s1": [280.0, 60.0],
        "s125": [240.0, 60.0],
        "s15": [200.0, 60.0],
        "p025": [100.0, 60.0],
        "p05": [160.0, 60.0],
        "p075": [220.0, 60.0],
        "p1": [280.0, 60.0],
        "p125": [240.0, 60.0],
        "p15": [200.0, 60.0],
        "cur10": 1.0,
        "cur15": 1.5,
        "cb_proc": 0,
        "can_proc": True,
        "auto_reached_15": True,
        "rt_ok": True,
        "auto_max_err": 0.0,
        "auto_pts": {
            "15": {"cur": 0.25, "pos": [100.0, 60.0]},
            "30": {"cur": 0.50, "pos": [160.0, 60.0]},
            "45": {"cur": 0.75, "pos": [220.0, 60.0]},
            "60": {"cur": 1.00, "pos": [280.0, 60.0]},
            "75": {"cur": 1.25, "pos": [240.0, 60.0]},
            "90": {"cur": 1.50, "pos": [200.0, 60.0]},
        },
    }
    for hz_v, tks_v, want in ((4.0, 6, True), (8.0, 12, True), (12.0, 18, True), (8.0, 2, False)):
        ap_c = {
            "AnimRoot/AnimPlayer": {
                "slide_1": {
                    "len": 2.0,
                    "len_exact_2": True,
                    "ap_active": True,
                    "tracks": base_tr,
                    "sampled": dict(base_smp, auto_hz=hz_v, auto_ticks=tks_v),
                }
            }
        }
        assert mod._evaluate_anim_target(ap_c, "slide_1")[2] is want


def test_r27_rscc_normals_tangents_cli_and_cua_regressions(tmp_path: Path) -> None:
    """Verify Round-27 fixes for all 9 Round-26 must_fix items."""
    import importlib.util
    import json
    import struct

    from verifier import grade

    # 1. AUD-RSCC-REFERENCE-FRAMING / grading/rscc-trailer: exact 4-byte RSCC closing trailer required
    blk = b"XYZ123"
    good_rscc = b"RSCC" + struct.pack("<IIII", 2, 4096, 10, len(blk)) + blk + b"RSCC"
    p_ok = tmp_path / "good.res"
    p_ok.write_bytes(good_rscc)
    assert grade._validate_rsrc_container(p_ok) is True
    for tag, bad_bytes in (
        ("trunc", good_rscc[:-4]),
        ("zero_trailer", good_rscc[:-4] + b"\x00\x00\x00\x00"),
        ("trailing", good_rscc + b"X"),
    ):
        pb = tmp_path / f"{tag}.res"
        pb.write_bytes(bad_bytes)
        assert grade._validate_rsrc_container(pb) is False

    # 2. AUD-GLTF-NORMAL-VALIDATION: non-unit normals rejected; oriented normal & tangent frame dumped in _STOCK_INSPECT_GD
    verts = struct.pack("<9f", 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0)
    norms_ok = struct.pack("<9f", 0.0, 0.0, 1.0, 0.0, 0.0, 1.0, 0.0, 0.0, 1.0)
    norms_2x = struct.pack("<9f", 0.0, 0.0, 2.0, 0.0, 0.0, 2.0, 0.0, 0.0, 2.0)

    def _mk_norm_glb(nbytes: bytes) -> bytes:
        bb = verts + nbytes
        obj = {
            "asset": {"version": "2.0"},
            "buffers": [{"byteLength": len(bb)}],
            "bufferViews": [
                {"buffer": 0, "byteOffset": 0, "byteLength": len(verts)},
                {"buffer": 0, "byteOffset": len(verts), "byteLength": len(nbytes)},
            ],
            "accessors": [
                {"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3", "min": [0, 0, 0], "max": [1, 1, 0]},
                {"bufferView": 1, "componentType": 5126, "count": 3, "type": "VEC3"},
            ],
            "meshes": [{"primitives": [{"attributes": {"POSITION": 0, "NORMAL": 1}}]}],
        }
        jb = json.dumps(obj).encode("utf-8")
        jb += b" " * ((-len(jb)) % 4)
        bb += b"\x00" * ((-len(bb)) % 4)
        return b"glTF" + struct.pack("<IIII", 2, 12 + 8 + len(jb) + 8 + len(bb), len(jb), 0x4E4F534A) + jb + struct.pack("<II", len(bb), 0x004E4942) + bb

    p_nok = tmp_path / "n_ok.glb"
    p_n2x = tmp_path / "n_2x.glb"
    p_nok.write_bytes(_mk_norm_glb(norms_ok))
    p_n2x.write_bytes(_mk_norm_glb(norms_2x))
    assert grade._validate_glb_container(p_nok) is True
    assert grade._validate_glb_container(p_n2x) is False
    assert "nd=%.2f" in grade._STOCK_INSPECT_GD
    assert "tan=%.2f:%.2f:%.2f" in grade._STOCK_INSPECT_GD

    # 3. CLI coverage cases present in cases.json
    cases_data = json.loads((TASK / "tests/data/cases/cases.json").read_text(encoding="utf-8"))["cases"]
    cids = {c["id"] for c in cases_data}
    for req in (
        "cli/script_project_free_rel",
        "cli/script_project_free_abs",
        "cli/script_project_free_check_only",
        "cli/script_project_free_missing",
        "cli/path_selection_cwd",
        "cli/path_selection_rel",
        "cli/path_selection_abs",
        "cli/path_selection_invalid",
    ):
        assert req in cids

    # 4. CUA fixes: cua05 detail_enabled, cua07 odd rates (5 Hz, 159 Hz), cua09 exact locale & key lookup
    spec = importlib.util.spec_from_file_location("cua_inspect_r27", TASK / "tests/cua/inspect.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert "not smat.detail_enabled" in mod._CUA_STOCK_INSPECT_GD
    assert 'TranslationServer.compare_locales("en"' not in mod._CUA_STOCK_INSPECT_GD
    assert 'TranslationServer.compare_locales("en"' not in mod._CUA_CHECK_SHADER_RT_GD

    base_tr = [
        {
            "path": "Mover:position",
            "type": 0,
            "interp": 1,
            "update_mode": 0,
            "transitions": [1.0, 1.0, 1.0],
            "enabled": True,
            "resolves_direct_mover": True,
            "times": [0.0, 1.0, 1.5],
            "vals": [[40.0, 60.0], [280.0, 60.0], [200.0, 60.0]],
            "vtypes": ["Vector2", "Vector2", "Vector2"],
        }
    ]
    base_smp = {
        "s025": [100.0, 60.0],
        "s05": [160.0, 60.0],
        "s075": [220.0, 60.0],
        "s1": [280.0, 60.0],
        "s125": [240.0, 60.0],
        "s15": [200.0, 60.0],
        "p025": [100.0, 60.0],
        "p05": [160.0, 60.0],
        "p075": [220.0, 60.0],
        "p1": [280.0, 60.0],
        "p125": [240.0, 60.0],
        "p15": [200.0, 60.0],
        "cur10": 1.0,
        "cur15": 1.5,
        "cb_proc": 0,
        "can_proc": True,
        "auto_reached_15": True,
        "rt_ok": True,
        "auto_max_err": 0.0,
        "auto_hz": 5.0,
        "auto_ticks": 8,
        "auto_pts": {
            "15": {"cur": 0.2, "pos": [88.0, 60.0]},
            "30": {"cur": 0.6, "pos": [184.0, 60.0]},
            "45": {"cur": 0.8, "pos": [232.0, 60.0]},
            "60": {"cur": 1.0, "pos": [280.0, 60.0]},
            "75": {"cur": 1.2, "pos": [248.0, 60.0]},
            "90": {"cur": 1.6, "pos": [200.0, 60.0]},
        },
    }
    ap_r5 = {"AnimRoot/AnimPlayer": {"slide_1": {"len": 2.0, "len_exact_2": True, "ap_active": True, "tracks": base_tr, "sampled": base_smp}}}
    assert mod._evaluate_anim_target(ap_r5, "slide_1")[2] is True

    # Low physics rates (1 Hz, 2 Hz, 3 Hz) must also pass when automatic ticks match the clock
    smp_3hz = dict(base_smp)
    smp_3hz["auto_hz"] = 3.0
    smp_3hz["auto_ticks"] = 5
    smp_3hz["auto_pts"] = {
        "15": {"cur": 1.0 / 3.0, "pos": [120.0, 60.0]},
        "30": {"cur": 2.0 / 3.0, "pos": [200.0, 60.0]},
        "60": {"cur": 1.0, "pos": [280.0, 60.0]},
        "90": {"cur": 5.0 / 3.0, "pos": [200.0, 60.0]},
    }
    ap_r3 = {"AnimRoot/AnimPlayer": {"slide_1": {"len": 2.0, "len_exact_2": True, "ap_active": True, "tracks": base_tr, "sampled": smp_3hz}}}
    assert mod._evaluate_anim_target(ap_r3, "slide_1")[2] is True


def test_r28_gltf_accessor_schema_and_inspect_helpers(tmp_path: Path) -> None:
    """Validate glTF accessor normalized/min/max schema rules, UNKNOWN parent symlinks, and CUA13 script helpers."""
    import importlib.util
    import struct

    from verifier import grade

    # 1. glTF accessor schema: valid control vs normalized FLOAT vs out-of-range uint8 min/max
    pos_bytes = struct.pack("<9f", 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0)
    idx_bytes = struct.pack("<3B", 0, 1, 2) + b"\x00"
    bin_blob = pos_bytes + idx_bytes
    base_doc = {
        "asset": {"version": "2.0"},
        "buffers": [{"byteLength": len(bin_blob)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": len(pos_bytes)},
            {"buffer": 0, "byteOffset": len(pos_bytes), "byteLength": 3},
        ],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": 3,
                "type": "VEC3",
                "min": [0.0, 0.0, 0.0],
                "max": [1.0, 1.0, 0.0],
            },
            {
                "bufferView": 1,
                "componentType": 5121,
                "count": 3,
                "type": "SCALAR",
                "min": [0],
                "max": [2],
            },
        ],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]}],
    }
    assert grade._validate_gltf_document(base_doc, base_dir=None, bin_chunk=bin_blob) is True

    import copy

    bad_norm = copy.deepcopy(base_doc)
    bad_norm["accessors"][0]["normalized"] = True
    assert grade._validate_gltf_document(bad_norm, base_dir=None, bin_chunk=bin_blob) is False

    bad_bounds = copy.deepcopy(base_doc)
    bad_bounds["accessors"][1]["min"] = [-1]
    bad_bounds["accessors"][1]["max"] = [99999]
    assert grade._validate_gltf_document(bad_bounds, base_dir=None, bin_chunk=bin_blob) is False

    bad_mismatch = copy.deepcopy(base_doc)
    bad_mismatch["accessors"][1]["max"] = [5]
    assert grade._validate_gltf_document(bad_mismatch, base_dir=None, bin_chunk=bin_blob) is False

    no_opt_bounds = copy.deepcopy(base_doc)
    del no_opt_bounds["accessors"][1]["min"]
    del no_opt_bounds["accessors"][1]["max"]
    assert grade._validate_gltf_document(no_opt_bounds, base_dir=None, bin_chunk=bin_blob) is True

    # 2. _check_file_exists returns UNKNOWN on parent symlink traversal instead of False
    spec = importlib.util.spec_from_file_location("cua_inspect_r28", TASK / "tests/cua/inspect.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    (real_dir / "first_scene.tscn").write_text("[gd_scene format=3]\n", encoding="utf-8")
    root = tmp_path / "sub"
    root.mkdir()
    (root / "demo_empty").symlink_to(real_dir)
    assert mod._check_file_exists(root, "demo_empty/first_scene.tscn") == "UNKNOWN"
    (root / "clean_empty").mkdir()
    assert mod._check_file_exists(root, "clean_empty/first_scene.tscn") is False

    # 3. Serialized script path and seed preservation helpers
    tscn_stale = (
        '[gd_scene load_steps=2 format=3]\n'
        '[ext_resource type="Script" uid="uid://abc" path="res://main.gd" id="1"]\n'
        '[node name="Main" type="Node2D"]\n'
        'script = ExtResource("1")\n'
    )
    assert mod._extract_root_serialized_script_path(tscn_stale) == "res://main.gd"
    seed_gd = 'extends Node2D\n\nconst SCORE_VALUE := 46\n\nfunc _ready() -> void:\n\tprint("SCORE=%d" % SCORE_VALUE)\n'
    good_gd = seed_gd + "\nfunc _on_box_mouse_entered() -> void:\n\tpass\n"
    erased_gd = "extends Node2D\n\nfunc _on_box_mouse_entered() -> void:\n\tpass\n"
    changed_gd = seed_gd.replace("46", "47") + "\nfunc _on_box_mouse_entered() -> void:\n\tpass\n"
    assert mod._check_main_script_seed_preserved(good_gd, seed_gd) is True
    assert mod._check_main_script_seed_preserved(erased_gd, seed_gd) is False
    assert mod._check_main_script_seed_preserved(changed_gd, seed_gd) is False


def test_r29_audit_coverage_and_cua_regressions(tmp_path: Path) -> None:
    """Verify Round-29 fixes for all 22 Round-28 must_fix items and 2 audit warnings."""
    import copy
    import importlib.util
    import json
    import struct

    from verifier import grade

    # 1. AUD-ANIMATION-CURVE-SAMPLING: dense 60fps-aligned common animation sampling grid
    assert "clampi(int(round(a.length * 60.0)), 30, 120)" in grade._STOCK_INSPECT_GD

    # 2. AUD-GLTF-TIME-BOUNDS: animations[].samplers[].input requires both min and max
    t_bytes = struct.pack("<3f", 0.0, 0.5, 1.0)
    v_bytes = struct.pack("<9f", 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 2.0, 0.0, 0.0)
    anim_bin = t_bytes + v_bytes
    anim_doc = {
        "asset": {"version": "2.0"},
        "buffers": [{"byteLength": len(anim_bin)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": len(t_bytes)},
            {"buffer": 0, "byteOffset": len(t_bytes), "byteLength": len(v_bytes)},
        ],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": 3, "type": "SCALAR", "min": [0.0], "max": [1.0]},
            {"bufferView": 1, "componentType": 5126, "count": 3, "type": "VEC3"},
        ],
        "nodes": [{"name": "N0"}],
        "animations": [
            {
                "samplers": [{"input": 0, "output": 1, "interpolation": "LINEAR"}],
                "channels": [{"sampler": 0, "target": {"node": 0, "path": "translation"}}],
            }
        ],
    }
    assert grade._validate_gltf_document(anim_doc, base_dir=None, bin_chunk=anim_bin) is True
    for drop_k in ("min", "max"):
        bad_anim = copy.deepcopy(anim_doc)
        del bad_anim["accessors"][0][drop_k]
        assert grade._validate_gltf_document(bad_anim, base_dir=None, bin_chunk=anim_bin) is False

    # 3. AUD-DIAGNOSTIC-PATH-PARITY: absolute work_dir path in diagnostic lines canonicalizes to res://
    wd = "/tmp/work_abs_test"
    gold_err = "SCRIPT ERROR: Parse Error: Unexpected token\n   at: GDScript::reload (res://bad.gd:2)\n"
    sub_err = f"SCRIPT ERROR: Parse Error: Unexpected token\n   at: GDScript::reload ({wd}/bad.gd:2)\n"
    assert compare.mask_terminal(gold_err, wd) == compare.mask_terminal(sub_err, wd)
    assert "res://bad.gd:2" in compare.mask_terminal(sub_err, wd)

    # 4. AUD-INTEGER-FLOAT-TOLERANCE: integer gold requires exact Decimal equality even vs float/exponent sub
    assert compare.compare_text("MARSHALLS -987654321012 42", "MARSHALLS -987654321012 42")
    assert not compare.compare_text("MARSHALLS -987654321012", "MARSHALLS -987654324224.0")
    assert not compare.compare_text("MARSHALLS -987654321012", "MARSHALLS -9.8765432e11")
    assert not compare.compare_text("count=1000000", "count=1000000.1", rel_tol=1e-4, abs_tol=1e-4)
    # Exact decimal representation of the same integer is permitted only when mathematically equal
    assert compare.compare_text("val=42", "val=42.0")

    # 5. AUD-DOC-XML-DEPTH: deeply nested XML (>256) returns False cleanly without RecursionError
    deep_xml = tmp_path / "deep.xml"
    good_xml = tmp_path / "good.xml"
    good_xml.write_bytes(b'<?xml version="1.0" encoding="UTF-8" ?><class name="A"/>\n')
    deep_xml.write_bytes(b'<?xml version="1.0" encoding="UTF-8" ?>' + b"<a>" * 500 + b"</a>" * 500)
    assert compare.compare_xml(good_xml, good_xml) is True
    assert compare.compare_xml(good_xml, deep_xml) is False
    assert compare.compare_xml(deep_xml, deep_xml) is False

    # 6. AUD-TEXT-FILE-TERMINAL-MASK: .txt file comparison preserves engine-like lines (no terminal noise stripping)
    txt_a = tmp_path / "out_a.txt"
    txt_b = tmp_path / "out_b.txt"
    txt_a.write_text("HEADER\nGodot Engine v4.8.stable - test\n   at: foo (res://a.gd:1)\n", encoding="utf-8")
    txt_b.write_text("HEADER\n", encoding="utf-8")
    assert compare.compare_file(txt_a, txt_a) is True
    assert compare.compare_file(txt_a, txt_b) is False

    # 7. Coverage cases present in cases.json
    cases_data = json.loads((TASK / "tests/data/cases/cases.json").read_text(encoding="utf-8"))["cases"]
    cids = {c["id"] for c in cases_data}
    assert "gui_controls/input_gui_vs_unhandled_world" in cids
    assert "scene/pause_process_modes" in cids

    # 8. CUA inspect.py Round-29 checks
    spec = importlib.util.spec_from_file_location("cua_inspect_r29", TASK / "tests/cua/inspect.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    insp_src = (TASK / "tests/cua/inspect.py").read_text(encoding="utf-8")

    # 8a. _check_main_script_seed_preserved rejects split/duplicated seed statements, accepts clean handler
    seed_gd = 'extends Node2D\n\nconst SCORE_VALUE := 46\n\nfunc _ready() -> void:\n\tprint("SCORE=%d" % SCORE_VALUE)\n'
    split_gd = (
        'extends Node2D\n\nconst SCORE_VALUE := 46\n\nfunc _ready() -> void:\n\tpass\n\n'
        'func _on_box_mouse_entered() -> void:\n\tprint("SCORE=%d" % SCORE_VALUE)\n'
    )
    twice_gd = seed_gd + '\tprint("SCORE=%d" % SCORE_VALUE)\n\nfunc _on_box_mouse_entered() -> void:\n\tpass\n'
    body_gd = seed_gd + '\nfunc _on_box_mouse_entered() -> void:\n\tprint("hovered")\n\tvar x := 1\n'
    assert mod._check_main_script_seed_preserved(body_gd, seed_gd) is True
    assert mod._check_main_script_seed_preserved(split_gd, seed_gd) is False
    assert mod._check_main_script_seed_preserved(twice_gd, seed_gd) is False

    # 8b. Canary, isolated SubViewport, viewport band check, startup vis, box occlusion, and top_level clip checks
    assert 'kind == "canary"' in mod._CUA_STOCK_INSPECT_GD
    assert "_stock_verify_physical_target" in insp_src
    assert "sv3.own_world_3d = true" in mod._CUA_STOCK_INSPECT_GD
    assert "dup_bands_ok" in mod._CUA_STOCK_INSPECT_GD
    assert "_startup_vis_ok" in mod._CUA_CHECK_PCK_SCENE_GD
    assert "max_row_miss" in mod._CUA_STOCK_INSPECT_GD
    assert "max_tile_miss" in mod._CUA_STOCK_INSPECT_GD
    clip_fn = mod._CUA_CHECK_PCK_SCENE_GD.split("func _has_clip_children_on_chain")[1].split("func _has_hidden_canvas_layer")[0]
    assert "top_level" not in clip_fn


def test_r30_audit_coverage_and_cua_regressions(tmp_path: Path) -> None:
    """Verify Round-30 fixes for all 18 Round-29 must_fix items."""
    import copy
    import importlib.util
    import json
    import struct

    from verifier import grade

    # 1. AUD-DIAGNOSTIC-PATH-PARITY: numbered GDScript backtrace frames normalize work_dir to res://
    wd = "/tmp/work_bt_test"
    gold_bt = "SCRIPT ERROR: Invalid get index '5'\n   (0) test (res://scripts/runtime/errors/array_bad_index.gd:3)\n"
    sub_bt = f"SCRIPT ERROR: Invalid get index '5'\n   (0) test ({wd}/scripts/runtime/errors/array_bad_index.gd:3)\n"
    assert compare.mask_terminal(gold_bt, wd) == compare.mask_terminal(sub_bt, wd)
    assert "(0) test (res://scripts/runtime/errors/array_bad_index.gd:3)" in compare.mask_terminal(sub_bt, wd)

    # 2. AUD-GLTF-SAMPLER-ORDER: reject duplicate, descending, and negative key times; accept nonuniform increasing
    def _mk_anim_doc(times_seq: tuple[float, ...]) -> tuple[dict, bytes]:
        tb = struct.pack(f"<{len(times_seq)}f", *times_seq)
        vb = struct.pack(f"<{3 * len(times_seq)}f", *[float(i) for i in range(3 * len(times_seq))])
        blob = tb + vb
        doc = {
            "asset": {"version": "2.0"},
            "buffers": [{"byteLength": len(blob)}],
            "bufferViews": [
                {"buffer": 0, "byteOffset": 0, "byteLength": len(tb)},
                {"buffer": 0, "byteOffset": len(tb), "byteLength": len(vb)},
            ],
            "accessors": [
                {
                    "bufferView": 0,
                    "componentType": 5126,
                    "count": len(times_seq),
                    "type": "SCALAR",
                    "min": [min(times_seq)],
                    "max": [max(times_seq)],
                },
                {"bufferView": 1, "componentType": 5126, "count": len(times_seq), "type": "VEC3"},
            ],
            "nodes": [{"name": "N0"}],
            "animations": [
                {
                    "samplers": [{"input": 0, "output": 1, "interpolation": "LINEAR"}],
                    "channels": [{"sampler": 0, "target": {"node": 0, "path": "translation"}}],
                }
            ],
        }
        return doc, blob

    for good_t in ((0.0, 0.5, 1.0), (0.0, 0.15, 0.85, 1.0)):
        d_ok, b_ok = _mk_anim_doc(good_t)
        assert grade._validate_gltf_document(d_ok, base_dir=None, bin_chunk=b_ok) is True
    for bad_t in ((0.0, 0.5, 0.5, 1.0), (0.0, 0.75, 0.25, 1.0), (-0.1, 0.5, 1.0)):
        d_bad, b_bad = _mk_anim_doc(bad_t)
        assert grade._validate_gltf_document(d_bad, base_dir=None, bin_chunk=b_bad) is False

    # 3. Coverage cases present in cases.json
    cases_data = json.loads((TASK / "tests/data/cases/cases.json").read_text(encoding="utf-8"))["cases"]
    cids = {c["id"] for c in cases_data}
    assert "gui_controls/input_action_edges" in cids
    assert "render_2d/camera2d_pan_zoom_hud" in cids
    assert "scene/async_coroutine_resumption" in cids

    # 4. CUA inspect.py Round-30 checks
    spec = importlib.util.spec_from_file_location("cua_inspect_r30", TASK / "tests/cua/inspect.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    # 4a. cua13/serialized-path-whitespace: leading spaces, tabs, multiline headers, and numeric IDs
    for variant in (
        '[gd_scene format=3]\n[ ext_resource type="Script" path="res://logic_90.gd" id="1" ]\n[ node name="Main" type="Node2D" ]\nscript = ExtResource( "1" )\n',
        '[gd_scene format=3]\n[\text_resource\ttype="Script"\tpath="res://logic_90.gd"\tid=1]\n[node name="Main" type="Node2D"]\nscript = ExtResource(1)\n',
        '[gd_scene format=3]\n[ext_resource\n  type="Script"\n  path="res://logic_90.gd"\n  id="scr_1"\n]\n[node name="Main" type="Node2D"]\nscript = ExtResource("scr_1")\n',
    ):
        assert mod._extract_root_serialized_script_path(variant) == "res://logic_90.gd"

    # 4b. Structural assertions for vertical occlusion, floor lit/shadow, bus metadata canary, and 30-frame clip check
    assert "max_col_miss" in mod._CUA_STOCK_INSPECT_GD
    assert "_floor_lit_and_shadow_match" in mod._CUA_STOCK_INSPECT_GD
    assert 'get_meta("_cua_canary"' in mod._CUA_STOCK_INSPECT_GD
    assert "if _draw_frames >= 30:" in mod._CUA_CHECK_PCK_SCENE_GD
    assert "_startup_title_crops" in mod._CUA_CHECK_PCK_SCENE_GD
    _ = (copy, tmp_path)


def test_r31_audit_coverage_and_cua_regressions(tmp_path: Path) -> None:
    """Verify Round-31 fixes for all 15 Round-30 must_fix items."""
    import copy
    import importlib.util
    import json
    import struct

    from verifier import grade

    # 1. AUD-DIAGNOSTIC-PATH-PARITY: bracketed [0] frames + CLI missing-script & invalid-path relative parity
    wd = "/tmp/work_r31"
    gold_bt = "SCRIPT ERROR: Invalid get index\n   [0] test (res://scripts/runtime/errors/array_bad_index.gd:3)\n"
    sub_bt = f"SCRIPT ERROR: Invalid get index\n   [0] test ({wd}/scripts/runtime/errors/array_bad_index.gd:3)\n"
    assert compare.mask_terminal(gold_bt, wd) == compare.mask_terminal(sub_bt, wd)
    assert "[0] test (res://scripts/runtime/errors/array_bad_index.gd:3)" in compare.mask_terminal(sub_bt, wd)
    assert compare.mask_terminal("ERROR: Can't load script: missing.gd", wd) == compare.mask_terminal(
        f"ERROR: Can't load script: {wd}/missing.gd", wd
    )
    assert compare.mask_terminal('Error: Couldn\'t load project data at path "not_here".', wd) == compare.mask_terminal(
        f'Error: Couldn\'t load project data at path "{wd}/not_here".', wd
    )

    # 2. AUD-DOCTOOL-OUTPUT-SET: doctool_native_class_xml uses collect_xml_tree="native_docs"
    cases_data = json.loads((TASK / "tests/data/cases/cases.json").read_text(encoding="utf-8"))["cases"]
    by_id = {c["id"]: c for c in cases_data}
    c_doc = by_id["cli/doctool_native_class_xml"]
    assert c_doc.get("collect_xml_tree") == "native_docs" and "collect_files" not in c_doc

    # 3. AUD-GLTF-CHANNEL-SCHEMA: duplicate (node, path) channel & invalid interpolation rejected; omitted LINEAR accepted
    tb = struct.pack("<3f", 0.0, 0.5, 1.0)
    vb = struct.pack("<9f", 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 2.0, 0.0, 0.0)
    blob = tb + vb
    base_anim = {
        "asset": {"version": "2.0"},
        "buffers": [{"byteLength": len(blob)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": len(tb)},
            {"buffer": 0, "byteOffset": len(tb), "byteLength": len(vb)},
        ],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": 3, "type": "SCALAR", "min": [0.0], "max": [1.0]},
            {"bufferView": 1, "componentType": 5126, "count": 3, "type": "VEC3"},
        ],
        "nodes": [{"name": "N0"}],
        "animations": [
            {
                "samplers": [{"input": 0, "output": 1}],
                "channels": [{"sampler": 0, "target": {"node": 0, "path": "translation"}}],
            }
        ],
    }
    assert grade._validate_gltf_document(base_anim, base_dir=None, bin_chunk=blob) is True
    dup_ch = copy.deepcopy(base_anim)
    dup_ch["animations"][0]["samplers"].append({"input": 0, "output": 1, "interpolation": "STEP"})
    dup_ch["animations"][0]["channels"].append({"sampler": 1, "target": {"node": 0, "path": "translation"}})
    assert grade._validate_gltf_document(dup_ch, base_dir=None, bin_chunk=blob) is False
    for bad_interp in ("BEZIER", "linear", 1):
        bi_doc = copy.deepcopy(base_anim)
        bi_doc["animations"][0]["samplers"][0]["interpolation"] = bad_interp
        assert grade._validate_gltf_document(bi_doc, base_dir=None, bin_chunk=blob) is False

    # 4. AUD-GLTF-PRIMITIVE-TOPOLOGY: _dump_mesh includes surface_get_primitive_type & pt=%d
    assert "surface_get_primitive_type" in grade._STOCK_INSPECT_GD
    assert "pt=%d:tris=%d" in grade._STOCK_INSPECT_GD

    # 5. animation/runtime-player-playback case present
    assert "scene/animation_player_playback" in by_id

    # 6. CUA inspect.py Round-31 checks
    spec = importlib.util.spec_from_file_location("cua_inspect_r31", TASK / "tests/cua/inspect.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    # 6a. cua13 multiline script assignment & quoted key
    sc_nl = (
        '[gd_scene format=3]\n'
        '[ext_resource type="Script" path="res://logic_26.gd" id="1"]\n'
        '[node name="Main" type="Node2D"]\n'
        'script =\n  ExtResource("1")\n'
    )
    sc_qk = (
        '[gd_scene format=3]\n'
        '[ext_resource type="Script" path="res://logic_26.gd" id="1"]\n'
        '[node name="Main" type="Node2D"]\n'
        '"script" = ExtResource("1")\n'
    )
    assert mod._extract_root_serialized_script_path(sc_nl) == "res://logic_26.gd"
    assert mod._extract_root_serialized_script_path(sc_qk) == "res://logic_26.gd"

    # 6b. cua06/cua09 custom override detection
    pdir = tmp_path / "ov_proj"
    pdir.mkdir()
    (pdir / "project.godot").write_text(
        'config_version=5\n[application]\nconfig/project_settings_override="res://local.cfg"\n', encoding="utf-8"
    )
    (pdir / "local.cfg").write_text(
        '[internationalization]\nlocale/translation_remaps={"res://main.tscn": PackedStringArray("res://copy.tscn:en")}\n',
        encoding="utf-8",
    )
    assert mod._project_has_redirections(pdir) is True
    mod._strip_redirections_in_copy(pdir)
    assert "translation_remaps" not in (pdir / "local.cfg").read_text(encoding="utf-8")

    # 6c. Topological splitting gap + startup crop checks present
    assert "has_split" in mod._CUA_STOCK_INSPECT_GD
    assert "startup_crops_ok" in mod._CUA_CHECK_PCK_SCENE_GD


def test_r32_audit_and_cua_regressions(tmp_path: Path) -> None:
    """Verify Round-32 fixes for all 8 Round-31 must_fix items."""
    import importlib.util

    # 1. AUD-DIAGNOSTIC-PATH-PARITY: Invalid project path specified: stdout + project-relative frames/diagnostics
    wd = "/work/slot_1"
    assert compare.mask_terminal('Invalid project path specified: "not_here".', wd) == compare.mask_terminal(
        f'Invalid project path specified: "{wd}/not_here".', wd
    )
    assert compare.mask_terminal('Invalid project path specified: "not_here".', wd) == compare.mask_terminal(
        'Invalid project path specified: "res://not_here".', wd
    )
    assert compare.mask_terminal(
        "   [0] test (res://scripts/runtime/errors/array_bad_index.gd:3)", wd
    ) == compare.mask_terminal("   [0] test (scripts/runtime/errors/array_bad_index.gd:3)", wd)
    assert compare.mask_terminal("   at: GDScript::reload (res://bad.gd:2)", wd) == compare.mask_terminal(
        "   at: GDScript::reload (bad.gd:2)", wd
    )
    assert compare.mask_terminal("ERROR: Failed loading resource: res://bad.tscn", wd) == compare.mask_terminal(
        "ERROR: Failed loading resource: bad.tscn", wd
    )
    # Engine C++ frames must still be stripped by _TIMING_LINE
    assert compare.mask_terminal("   at: reload (modules/gdscript/gdscript.cpp:999)", wd) == ""

    # 2. CUA inspect.py Round-32 checks
    spec = importlib.util.spec_from_file_location("cua_inspect_r32", TASK / "tests/cua/inspect.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    # 2a. cua13 newline before '(' and newline before '='
    for sc in (
        '[gd_scene format=3]\n[ext_resource type="Script" path="res://logic_50.gd" id="1"]\n[node name="Main" type="Node2D"]\nscript = ExtResource\n ("1")\n',
        '[gd_scene format=3]\n[ext_resource type="Script" path="res://logic_50.gd" id="1"]\n[node name="Main" type="Node2D"]\nscript\n = ExtResource("1")\n',
    ):
        assert mod._extract_root_serialized_script_path(sc) == "res://logic_50.gd"

    # 2b. Connected matched fill components, per-column dead-run checks, and bus EOF canary
    assert "second_cc" in mod._CUA_STOCK_INSPECT_GD
    assert "max_dead_run >= 3" in mod._CUA_STOCK_INSPECT_GD
    assert "dead_c >= 3" in mod._CUA_CHECK_PCK_SCENE_GD
    # 3. Round-33 fixes: sentence-ending period in diagnostic path parity, inline first assignment, interior solid-miss hole, same-frame bg
    assert compare.mask_terminal("ERROR: Failed loading resource: res://broken.tscn.", wd) == compare.mask_terminal(
        "ERROR: Failed loading resource: broken.tscn.", wd
    )
    assert compare.mask_terminal("ERROR: Failed loading scene: res://nonexistent_scene.tscn.", wd) == compare.mask_terminal(
        "ERROR: Failed loading scene: nonexistent_scene.tscn.", wd
    )
    assert compare.mask_terminal("ERROR: Failed loading resource: res://missing.gd.", wd) == compare.mask_terminal(
        "ERROR: Failed loading resource: missing.gd.", wd
    )
    sc_inline = (
        '[gd_scene format=3]\n'
        '[ext_resource type="Script" path="res://logic_37.gd" id="1"]\n'
        '[node name="Main" type="Node2D" unique_id=1087141363] script = ExtResource("1")\n'
    )
    assert mod._extract_root_serialized_script_path(sc_inline) == "res://logic_37.gd"
    assert "max_solid_miss_cc" in mod._CUA_STOCK_INSPECT_GD
    assert "bg_bins" in mod._CUA_CHECK_PCK_SCENE_GD
    # 4. Round-34 fixes: Jolt transient job-queue warning normalization, adjacent .tscn headers, raw miss CC + ref_mask startup check
    jolt_noisy = (
        "WARNING: Jolt Physics job system exceeded the maximum number of jobs. "
        "This should not happen. Please report this. Waiting for jobs to become available...\n"
        "     at: QueueJob (modules/jolt_physics/jolt_job_system.cpp:212)\n"
        "REAL_OUTPUT=1\n"
    )
    assert compare.mask_terminal(jolt_noisy, wd) == "REAL_OUTPUT=1"
    assert "WARNING: real physics warning" in compare.mask_terminal("WARNING: real physics warning\nREAL_OUTPUT=1\n", wd)
    for sc_adj in (
        '[gd_scene format=3]\n[ext_resource type="Script" path="res://logic_73.gd" id="1"] [node name="Main" type="Node2D"]\nscript = ExtResource("1")\n',
        '[gd_scene format=3][ext_resource type="Script" path="res://logic_73.gd" id="1"][node name="Main" type="Node2D"]script=ExtResource("1")\n',
    ):
        assert mod._extract_root_serialized_script_path(sc_adj) == "res://logic_73.gd"
    assert "max_raw_miss_cc" in mod._CUA_STOCK_INSPECT_GD
    assert "s_clip_ok" in mod._CUA_CHECK_PCK_SCENE_GD
    # 5. Round-35 fixes: AUD-01 NUL import sidecar, AUD-02 deadline clamping, AUD-07 ./-prefixed paths,
    #    AUD-11/12/13 secondary movie stream + visual_terminal, cua13 \u005f & multiline ; string, cua15 comment
    assert compare.mask_terminal("ERROR: Failed loading resource: ./missing.gd.", wd) == compare.mask_terminal(
        "ERROR: Failed loading resource: res://missing.gd.", wd
    )
    assert compare.mask_terminal(
        "   [0] test (./scripts/runtime/errors/array_bad_index.gd:3)", wd
    ) == compare.mask_terminal("   [0] test (res://scripts/runtime/errors/array_bad_index.gd:3)", wd)
    assert compare.mask_terminal("Can't load script: ./missing.gd", wd) == compare.mask_terminal(
        "Can't load script: missing.gd", wd
    )
    # AUD-01: NUL byte in quoted import product path must record dangling marker, never raise ValueError
    from verifier import grade

    imp_w = tmp_path / "imp_nul_w"
    imp_w.mkdir()
    (imp_w / "icon.svg.import").write_text('dest_files=["res://.godot/imported/icon.ctex\x00"]\n')
    imp_out = tmp_path / "imp_nul_out"
    got_imp = grade._collect_new_files(
        imp_w, {}, imp_out, family="cli", mode="headless", collect_import_products=True
    )
    assert any(k.startswith("dangling_import://icon.svg.import#0") for k in got_imp)
    # AUD-13: mask_visual_terminal keeps script prints & ERRORs while stripping engine banner
    vout, verr = compare.mask_visual_terminal(
        "Godot Engine v4.8.stable\nOpenGL API 3.3\nVS_NODES=5\n",
        "WARNING: Could not set V-Sync mode\nSCRIPT ERROR: Invalid call.\n",
    )
    assert vout == "VS_NODES=5"
    assert verr == "SCRIPT ERROR: Invalid call."
    # cua13: unicode escape \u005f in header path + continuation line starting with ';' inside quoted metadata string
    sc_u = (
        '[gd_scene format=3]\n'
        '[ext_resource type="Script" path="res://logic\\u005f67.gd" id="1"]\n'
        '[node name="Main" type="Node2D"]\n'
        'metadata/note = "line1\n;not_a_comment"\n'
        'script = ExtResource("1")\n'
    )
    assert mod._extract_root_serialized_script_path(sc_u) == "res://logic_67.gd"
    # cua15: commented translation_remaps or empty {} must not trigger redirections
    p15 = tmp_path / "p15"
    p15.mkdir()
    (p15 / "project.godot").write_text('config_version=5\n; translation_remaps\n[internationalization]\ntranslation_remaps={}\n')
    assert mod._project_has_redirections(p15) is False
    (p15 / "project.godot").write_text('config_version=5\n[internationalization]\ntranslation_remaps={"a": ["b"]}\n')
    assert mod._project_has_redirections(p15) is True
    # 6. Round-36 fixes: locale/translation_remaps, \/ & Resource("res://..."), stdout ERROR preserved in mask_visual_terminal
    (p15 / "project.godot").write_text(
        'config_version=5\n[internationalization]\nlocale/translation_remaps={"res://swatch.png": PackedStringArray("res://local.ctex:en")}\n'
    )
    assert mod._project_has_redirections(p15) is True
    (p15 / "project.godot").write_text('config_version=5\n[internationalization]\nlocale/translation_remaps={}\n')
    assert mod._project_has_redirections(p15) is False
    for sc_r36 in (
        '[gd_scene format=3]\n[ext_resource type="Script" path="res:\\/\\/logic_17.gd" id="1"]\n[node name="Main" type="Node2D"]\nscript = ExtResource("1")\n',
        '[gd_scene format=3]\n[node name="Main" type="Node2D"]\nscript = Resource("res://logic_17.gd")\n',
    ):
        assert mod._extract_root_serialized_script_path(sc_r36) == "res://logic_17.gd"
    vout_e, verr_e = compare.mask_visual_terminal("SCRIPT ERROR: Invalid call.\nERROR: Failed to load resource\n", "")
    assert "SCRIPT ERROR: Invalid call." in vout_e
    assert "ERROR: Failed to load resource" in vout_e
    assert verr_e == ""
    _ = tmp_path


def test_round38_audit_and_title_opacity(tmp_path: Path) -> None:
    import base64
    import gzip
    import importlib.util
    import json
    import struct
    import threading
    import time

    from verifier import grade

    # 1. AUD-01: Long nested relative path (>255 chars) with missing import product must NOT raise ENAMETOOLONG
    long_w = tmp_path / "long_w"
    nested = long_w
    for i in range(14):
        nested = nested / f"dir_{i:02d}_segment_1234"
    nested.mkdir(parents=True)
    imp_f = nested / "asset.png.import"
    imp_f.write_text('dest_files=["res://.godot/imported/missing.ctex"]\n', encoding="utf-8")
    rel_long = str(imp_f.relative_to(long_w))
    assert len(rel_long) > 255
    got_long = grade._collect_new_files(
        long_w, {}, tmp_path / "long_out", family="cli", mode="headless", collect_import_products=True
    )
    assert f"dangling_import://{rel_long}#0.ctex" in got_long
    assert got_long[f"dangling_import://{rel_long}#0.ctex"].is_file()

    # 2. AUD-02: Iterative normalize_tscn survives >1100 deep sub_resource chain + 5000-digit glTF JSON fails cleanly
    subs = ['[sub_resource type="Resource" id="S0"]\nval = 0\n']
    for i in range(1, 1150):
        subs.append(f'[sub_resource type="Resource" id="S{i}"]\nnext = SubResource("S{i - 1}")\n')
    deep_tres = '[gd_resource type="Resource" format=3]\n' + "".join(subs) + '[resource]\nroot = SubResource("S1149")\n'
    norm_deep = compare.normalize_tscn(deep_tres)
    assert "SUB1149" in norm_deep
    huge_gltf = tmp_path / "huge.gltf"
    huge_gltf.write_text('{"asset":{"version":"2.0"},"buffers":[{"byteLength":' + ("9" * 5000) + "}]}", encoding="utf-8")
    assert grade._validate_gltf_json_file(huge_gltf) is False

    # 3. AUD-08: Local file:// URIs rooted in work_dir normalize to res:// cleanly across parser/analyzer/runtime stderr
    wd_p = tmp_path / "proj_work"
    wd_p.mkdir()
    wd = str(wd_p)
    uri_pfx = wd_p.as_uri() + "/"
    stock_err = "SCRIPT ERROR: Division by zero error in operator '/'.\n   at: subtest_int (res://scripts/runtime/errors/division_by_zero.gd:3)\n"
    uri_err = stock_err.replace("res://", uri_pfx)
    lh_err = stock_err.replace("res://", f"file://localhost{wd}/")
    assert compare.mask_terminal(uri_err, wd) == compare.mask_terminal(stock_err, wd)
    assert compare.mask_terminal(lh_err, wd) == compare.mask_terminal(stock_err, wd)
    assert compare.mask_terminal(f"Can't load script: {uri_pfx}missing.gd", wd) == compare.mask_terminal(
        "Can't load script: missing.gd", wd
    )

    # 4. AUD-09: Logical user:// collection works for stock app_userdata, renamed dirs, and sentinel-rooted custom dirs
    w_u = tmp_path / "w_u"
    w_u.mkdir()
    h_stock = tmp_path / "h_stock"
    (h_stock / ".local/share/godot/app_userdata/Case").mkdir(parents=True)
    (h_stock / ".local/share/godot/app_userdata/Case/c_0.bin").write_bytes(b"GCPF0")
    (h_stock / ".local/share/godot/app_userdata/Case/enc.bin").write_bytes(b"ENC")
    (h_stock / ".config/godot").mkdir(parents=True)
    (h_stock / ".config/godot/editor_settings-4.tres").write_text("[gd_resource]\n")
    got_stock = grade._collect_new_files(w_u, {}, tmp_path / "out_stock", family="core_io", mode="headless", home=h_stock, collect_user=True)
    assert set(got_stock.keys()) == {"user://c_0.bin", "user://enc.bin"}

    h_alt = tmp_path / "h_alt"
    (h_alt / ".local/share/godot/Case").mkdir(parents=True)
    (h_alt / ".local/share/godot/Case/c_0.bin").write_bytes(b"GCPF0")
    (h_alt / ".local/share/godot/Case/enc.bin").write_bytes(b"ENC")
    (h_alt / ".config/godot").mkdir(parents=True)
    (h_alt / ".config/godot/editor_settings-4.tres").write_text("[gd_resource]\n")
    got_alt = grade._collect_new_files(w_u, {}, tmp_path / "out_alt", family="core_io", mode="headless", home=h_alt, collect_user=True)
    assert set(got_alt.keys()) == {"user://c_0.bin", "user://enc.bin"}

    h_sent = tmp_path / "h_sent"
    (h_sent / "custom_engine/data/sub").mkdir(parents=True)
    (h_sent / "custom_engine/data/.verifier_user_root").write_text("1")
    (h_sent / "custom_engine/data/sub/mat.res").write_bytes(b"RSRC")
    got_sent = grade._collect_new_files(w_u, {}, tmp_path / "out_sent", family="core_io", mode="headless", home=h_sent, collect_user=False)
    assert set(got_sent.keys()) == {"user://sub/mat.res"}

    # Sentinel inside .godot under HOME or project work dir must still be discovered while keeping unrelated caches out
    h_dot = tmp_path / "h_dot"
    (h_dot / ".godot/userdata").mkdir(parents=True)
    (h_dot / ".godot/userdata/.verifier_user_root").write_text("1")
    (h_dot / ".godot/userdata/c_0.bin").write_bytes(b"GCPF0")
    (h_dot / ".godot/shader_cache").mkdir(parents=True)
    (h_dot / ".godot/shader_cache/junk.bin").write_bytes(b"JUNK")
    got_hdot = grade._collect_new_files(w_u, {}, tmp_path / "out_hdot", family="core_io", mode="headless", home=h_dot, collect_user=True)
    assert set(got_hdot.keys()) == {"user://c_0.bin"}

    w_dot = tmp_path / "w_dot"
    (w_dot / ".godot/userdata").mkdir(parents=True)
    (w_dot / ".godot/userdata/.verifier_user_root").write_text("1")
    (w_dot / ".godot/userdata/bundle.scn").write_bytes(b"RSRC")
    h_empty = tmp_path / "h_empty"
    h_empty.mkdir()
    got_wdot = grade._collect_new_files(w_dot, {}, tmp_path / "out_wdot", family="classdb_sweep", mode="headless", home=h_empty, collect_user=False)
    assert set(got_wdot.keys()) == {"user://bundle.scn"}

    # 5. AUD-10: glTF and GLB validators accept integral float/exponent JSON numbers (3.0, 1e2) while rejecting 3.5 and bool
    bin_data = struct.pack("<9f", 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0)
    b64_uri = "data:application/octet-stream;base64," + base64.b64encode(bin_data).decode("ascii")
    gltf_doc = {
        "asset": {"version": "2.0"},
        "buffers": [{"uri": b64_uri, "byteLength": 36.0}],
        "bufferViews": [{"buffer": 0.0, "byteOffset": 0.0, "byteLength": 36.0}],
        "accessors": [
            {
                "bufferView": 0.0,
                "byteOffset": 0.0,
                "componentType": 5126.0,
                "count": 3.0,
                "type": "VEC3",
                "min": [0.0, 0.0, 0.0],
                "max": [1.0, 1.0, 0.0],
            }
        ],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0.0}}]}],
    }
    assert grade._validate_gltf_document(gltf_doc, base_dir=tmp_path, bin_chunk=None) is True
    bad_frac = json.loads(json.dumps(gltf_doc))
    bad_frac["accessors"][0]["count"] = 3.5
    assert grade._validate_gltf_document(bad_frac, base_dir=tmp_path, bin_chunk=None) is False
    bad_bool = json.loads(json.dumps(gltf_doc))
    bad_bool["accessors"][0]["count"] = True
    assert grade._validate_gltf_document(bad_bool, base_dir=tmp_path, bin_chunk=None) is False

    # 6. AUD-12 & AUD-13: Two-stage --import must retain BOTH pre-import & final artifacts and reject exit-0 import ERRORs
    pout_clean, perr_clean = compare.mask_import_terminal(
        "Godot Engine v4.8.stable.custom_build\n\n[   0% ] \x1b[90mreimport | beep.wav\x1b[0m\n\x1b[92m[ DONE ]\x1b[39m reimport\n",
        "",
    )
    assert pout_clean == "" and perr_clean == ""
    pout_err, perr_err = compare.mask_import_terminal("", "ERROR: failed to import\n")
    assert pout_err == "" and perr_err == "ERROR: failed to import"

    # Synthetic two-stage runner: deleting artifacts during main step drops final keys, and exit-0 import ERROR scores 0.0
    bin_ok = tmp_path / "stub_ok.sh"
    bin_del = tmp_path / "stub_del.sh"
    bin_imp_err = tmp_path / "stub_imp_err.sh"
    for bp, body in (
        (
            bin_ok,
            '#!/bin/sh\nif [ "$1" = "--import" ]; then\n  mkdir -p .godot/imported\n  printf \'dest_files=["res://.godot/imported/a.sample"]\\n\' > a.wav.import\n  printf "SAMPLE" > .godot/imported/a.sample\n  exit 0\nfi\necho MAIN_OK\n',
        ),
        (
            bin_del,
            '#!/bin/sh\nif [ "$1" = "--import" ]; then\n  mkdir -p .godot/imported\n  printf \'dest_files=["res://.godot/imported/a.sample"]\\n\' > a.wav.import\n  printf "SAMPLE" > .godot/imported/a.sample\n  exit 0\nfi\nrm -f a.wav.import .godot/imported/a.sample\necho MAIN_OK\n',
        ),
        (
            bin_imp_err,
            '#!/bin/sh\nif [ "$1" = "--import" ]; then\n  mkdir -p .godot/imported\n  printf \'dest_files=["res://.godot/imported/a.sample"]\\n\' > a.wav.import\n  printf "SAMPLE" > .godot/imported/a.sample\n  echo "ERROR: failed to import" >&2\n  exit 0\nfi\necho MAIN_OK\n',
        ),
    ):
        bp.write_text(body, encoding="utf-8")
        bp.chmod(0o755)
    case_imp = {
        "id": "test/two_stage_import",
        "family": "cli",
        "mode": "headless",
        "pre_args": ["--import"],
        "args": ["--main"],
        "collect_import_products": True,
        "files": {"a.wav": "RIFF"},
    }
    ro_ok = grade._run_one(
        bin_ok, case_imp, tmp_path, tmp_path / "w1", tmp_path / "h1", tmp_path / "o1",
        uid=None, use_netns=False, wrap_setarch=[], display=None, timeout=10.0,
    )
    assert "pre_import::a.wav.import" in ro_ok.files and "a.wav.import" in ro_ok.files
    assert "pre_import::import_product://a.wav.import#0.sample" in ro_ok.files
    assert "import_product://a.wav.import#0.sample" in ro_ok.files
    ro_del = grade._run_one(
        bin_del, case_imp, tmp_path, tmp_path / "w2", tmp_path / "h2", tmp_path / "o2",
        uid=None, use_netns=False, wrap_setarch=[], display=None, timeout=10.0,
    )
    assert "pre_import::a.wav.import" in ro_del.files
    assert "a.wav.import" not in ro_del.files and "import_product://a.wav.import#0.sample" not in ro_del.files
    ro_err = grade._run_one(
        bin_imp_err, case_imp, tmp_path, tmp_path / "w3", tmp_path / "h3", tmp_path / "o3",
        uid=None, use_netns=False, wrap_setarch=[], display=None, timeout=10.0,
    )
    assert ro_err.has_pre and "ERROR: failed to import" in ro_err.pre_stderr

    # 7. cua14: _verify_title_startup_opacity passes 1.0 & 0.99, fails 0.98, 0.85 on frame 29, and single-glyph dimming
    spec_i = importlib.util.spec_from_file_location("cua_inspect_r38", TASK / "tests/cua/inspect.py")
    assert spec_i is not None and spec_i.loader is not None
    mod_i = importlib.util.module_from_spec(spec_i)
    spec_i.loader.exec_module(mod_i)

    def _mk_title_crop(w: int, h: int, bg: int, alpha_left: float, alpha_right: float) -> list:
        buf = bytearray(w * h * 3)
        for y in range(h):
            for x in range(w):
                # Two synthetic glyph bands: cols 4..9 and cols 14..19, rows 2..7
                a = 0.0
                if 2 <= y <= 7 and 4 <= x <= 9:
                    a = alpha_left
                elif 2 <= y <= 7 and 14 <= x <= 19:
                    a = alpha_right
                # Match OpenGL3 sRGB framebuffer quantization where 0.99 -> 253 and 0.987 -> 252 on black
                v = min(255, int(a * 255.0 + (1.0 - a) * bg + 0.56))
                i = (y * w + x) * 3
                buf[i] = buf[i + 1] = buf[i + 2] = v
        b64 = base64.b64encode(gzip.compress(bytes(buf))).decode("ascii")
        return [40, 140, w, h, 40.0, 140.0, b64]

    def _mk_probes(frame_alphas: list[tuple[float, float]]) -> tuple[dict, dict]:
        # Reference is rendered at the exact 0.99 opacity floor (matching _CUA_CHECK_PCK_SCENE_GD)
        ref_b = _mk_title_crop(24, 10, 0, 0.99, 0.99)
        ref_w = _mk_title_crop(24, 10, 255, 0.99, 0.99)
        fb = [_mk_title_crop(24, 10, 0, al, ar) for al, ar in frame_alphas]
        fw = [_mk_title_crop(24, 10, 255, al, ar) for al, ar in frame_alphas]
        return {"frames": fb, "ref": ref_b}, {"frames": fw, "ref": ref_w}

    assert mod_i._verify_title_startup_opacity(*_mk_probes([(1.0, 1.0)] * 30)) is True
    assert mod_i._verify_title_startup_opacity(*_mk_probes([(0.99, 0.99)] * 30)) is True
    assert mod_i._verify_title_startup_opacity(*_mk_probes([(0.987, 0.987)] * 30)) is False
    assert mod_i._verify_title_startup_opacity(*_mk_probes([(0.98, 0.98)] * 30)) is False
    assert mod_i._verify_title_startup_opacity(*_mk_probes([(0.85, 0.85)] * 29 + [(1.0, 1.0)])) is False
    assert mod_i._verify_title_startup_opacity(*_mk_probes([(1.0, 0.85)] + [(1.0, 1.0)] * 29)) is False

    # Box full-interior HDR float16 check catches holes, 1-px border, and 0.989 vs 0.99 for any generated color
    def _mk_box_crop(bg: float, hole: tuple[int, int] | None = None, alpha: float = 1.0, rgb: tuple[float, float, float] = (0.94, 0.37, 0.09)) -> list:
        w, h = 20, 20
        vals: list[float] = []
        for y in range(h):
            for x in range(w):
                a = 0.0 if (hole is not None and hole[0] <= x < hole[0] + 2 and hole[1] <= y < hole[1] + 2) else alpha
                vals.extend(a * c + (1.0 - a) * bg for c in rgb)
        b64 = base64.b64encode(gzip.compress(struct.pack(f"<{w * h * 3}e", *vals))).decode("ascii")
        return [40, 40, w, h, 1.0, 0.0, 0.0, 1.0, -40.0, -40.0, float(w), float(h), b64]

    ref99_b = [0.99 * c for c in (0.94, 0.37, 0.09)]
    ref99_w = [0.99 * c + 0.01 for c in (0.94, 0.37, 0.09)]
    assert mod_i._verify_box_startup_opacity(
        {"frames": [_mk_box_crop(0.0)] * 30, "ref99": ref99_b},
        {"frames": [_mk_box_crop(1.0)] * 30, "ref99": ref99_w},
    ) is True
    assert mod_i._verify_box_startup_opacity(
        {"frames": [_mk_box_crop(0.0, alpha=0.99)] * 30, "ref99": ref99_b},
        {"frames": [_mk_box_crop(1.0, alpha=0.99)] * 30, "ref99": ref99_w},
    ) is True
    assert mod_i._verify_box_startup_opacity(
        {"frames": [_mk_box_crop(0.0, alpha=0.989)] * 30, "ref99": ref99_b},
        {"frames": [_mk_box_crop(1.0, alpha=0.989)] * 30, "ref99": ref99_w},
    ) is False
    assert mod_i._verify_box_startup_opacity(
        {"frames": [_mk_box_crop(0.0, hole=(7, 11))] * 29 + [_mk_box_crop(0.0)], "ref99": ref99_b},
        {"frames": [_mk_box_crop(1.0, hole=(7, 11))] * 29 + [_mk_box_crop(1.0)], "ref99": ref99_w},
    ) is False
    assert mod_i._verify_box_startup_opacity(
        {"frames": [_mk_box_crop(0.0, hole=(0, 0))] * 29 + [_mk_box_crop(0.0)], "ref99": ref99_b},
        {"frames": [_mk_box_crop(1.0, hole=(0, 0))] * 29 + [_mk_box_crop(1.0)], "ref99": ref99_w},
    ) is False
    # Shader-tinted Box (RGB *= 1.0, 0.99, 0.8) uniformly accepts 0.99 and rejects 0.9896
    for mult in (1.0, 0.99, 0.8):
        tinted = (0.94 * mult, 0.37 * mult, 0.09 * mult)
        assert mod_i._verify_box_startup_opacity(
            {"frames": [_mk_box_crop(0.0, alpha=0.99, rgb=tinted)] * 30, "ref99": ref99_b},
            {"frames": [_mk_box_crop(1.0, alpha=0.99, rgb=tinted)] * 30, "ref99": ref99_w},
        ) is True
        assert mod_i._verify_box_startup_opacity(
            {"frames": [_mk_box_crop(0.0, alpha=0.9896, rgb=tinted)] * 30, "ref99": ref99_b},
            {"frames": [_mk_box_crop(1.0, alpha=0.9896, rgb=tinted)] * 30, "ref99": ref99_w},
        ) is False
    # Scaled 2x Box (local size 10x10 -> 20x20 screen px): first edge column at x=0 (lpx=0.25) must be caught
    def _mk_scaled_box(bg: float, edge_alpha: float) -> list:
        w, h = 20, 20
        vals: list[float] = []
        for _y in range(h):
            for x in range(w):
                a = edge_alpha if x == 0 else 1.0
                vals.extend(a * c + (1.0 - a) * bg for c in (0.94, 0.37, 0.09))
        b64 = base64.b64encode(gzip.compress(struct.pack(f"<{w * h * 3}e", *vals))).decode("ascii")
        # inv_xf for Box at (40,40) with scale=(2,2) and local size=(10,10): lpx = 0.5*(ix-40) = 0.5*ix - 20
        return [40, 40, w, h, 0.5, 0.0, 0.0, 0.5, -20.0, -20.0, 10.0, 10.0, b64]

    assert mod_i._verify_box_startup_opacity([_mk_scaled_box(0.0, 1.0)] * 30, [_mk_scaled_box(1.0, 1.0)] * 30) is True
    assert mod_i._verify_box_startup_opacity([_mk_scaled_box(0.0, 0.95)] * 30, [_mk_scaled_box(1.0, 0.95)] * 30) is False
    _ = (threading, time)


def test_r39_cua_and_coverage_regressions(tmp_path: Path) -> None:
    """Verify Round-39 fixes for the 7 CUA blockers and 2 coverage gaps (C02, C03)."""
    import importlib.util
    import json

    from verifier import grade

    # 1. compare_json: structural equality (key order + whitespace invariant), float tol, strict bool/int, invalid JSON
    j1 = tmp_path / "a.json"
    j2 = tmp_path / "b.json"
    j3 = tmp_path / "c.json"
    j4 = tmp_path / "bad.json"
    j1.write_text('{"b": 1, "a": [true, 1.0000001, {"x": 2}]}\n', encoding="utf-8")
    j2.write_text('{\n  "a": [true, 1.0000002, {"x": 2}],\n  "b": 1\n}\n', encoding="utf-8")
    j3.write_text('{"b": true, "a": [true, 1.0000001, {"x": 2}]}\n', encoding="utf-8")
    j4.write_text("{not valid json", encoding="utf-8")
    assert compare.compare_json(j1, j2) is True
    assert compare.compare_file(j1, j2) is True
    assert compare.compare_json(j1, j3) is False
    assert compare.compare_json(j4, j4) is False

    # 2. grade._collect_new_files honors explicit empty collect_files=[]
    w_cf = tmp_path / "w_cf"
    w_cf.mkdir()
    (w_cf / "stale.pck").write_bytes(b"")
    assert grade._collect_new_files(w_cf, {}, tmp_path / "o_cf", family="cli_pack_mutate", mode="headless", collect_files=[]) == {}

    # 3. inspect.py checks: shader RT clean, PCK anchored to _total_frames, audio bus exact 2-bus/1-effect
    spec_i = importlib.util.spec_from_file_location("cua_inspect_r39", TASK / "tests/cua/inspect.py")
    assert spec_i is not None and spec_i.loader is not None
    mod_i = importlib.util.module_from_spec(spec_i)
    spec_i.loader.exec_module(mod_i)

    assert "_stage == 10" not in mod_i._CUA_CHECK_SHADER_RT_GD
    assert "_box_ref99_rgb" not in mod_i._CUA_CHECK_SHADER_RT_GD
    assert "_stage == 10" in mod_i._CUA_CHECK_PCK_SCENE_GD
    assert "RenderingServer.frame_pre_draw.connect(_on_frame_pre_draw)" in mod_i._CUA_CHECK_PCK_SCENE_GD
    assert "RenderingServer.frame_post_draw.connect(_on_frame_post_draw)" in mod_i._CUA_CHECK_PCK_SCENE_GD
    assert "_clone_root_for_draw30" in mod_i._CUA_CHECK_PCK_SCENE_GD
    assert "_swap_in_d30_clones" in mod_i._CUA_CHECK_PCK_SCENE_GD
    assert "RenderingServer.get_signal_connection_list(rs_sig)" in mod_i._CUA_CHECK_PCK_SCENE_GD
    assert "paused = true" not in mod_i._CUA_CHECK_PCK_SCENE_GD
    assert "_freeze_after_startup()" in mod_i._CUA_CHECK_PCK_SCENE_GD
    assert mod_i._count_box_mouse_entered_conns([]) == 0
    assert (
        mod_i._count_box_mouse_entered_conns(
            [
                {"source": "Box", "signal": "mouse_entered", "target": ".", "method": "_on_box_mouse_entered"},
                {"source": "Box", "signal": "mouse_exited", "target": ".", "method": "_other"},
            ]
        )
        == 1
    )

    # _evaluate_bus_target: accept exact 2 buses + 1 Reverb (both runtime and fallback); reject duplicate Reverb or extra 3rd bus
    bus_ok = (
        '[gd_resource type="AudioBusLayout" format=3]\n\n'
        '[sub_resource type="AudioEffectReverb" id="AudioEffectReverb_1"]\n'
        'resource_name = "Reverb"\n\n'
        '[resource]\n'
        'bus/1/name = &"EchoBus"\n'
        'bus/1/solo = false\n'
        'bus/1/mute = false\n'
        'bus/1/bypass_fx = false\n'
        'bus/1/volume_db = 0.0\n'
        'bus/1/send = &"Master"\n'
        'bus/1/effect/0/effect = SubResource("AudioEffectReverb_1")\n'
        'bus/1/effect/0/enabled = true\n'
    )
    bus_dup_fx = bus_ok + (
        'bus/1/effect/1/effect = SubResource("AudioEffectReverb_1")\n'
        'bus/1/effect/1/enabled = true\n'
    )
    bus_extra_bus = bus_ok + 'bus/2/name = &"Extra"\nbus/2/send = &"Master"\n'
    _, ok_objs = mod_i._summarize_bus_layout_fallback(bus_ok)
    _, dup_objs = mod_i._summarize_bus_layout_fallback(bus_dup_fx)
    _, ext_objs = mod_i._summarize_bus_layout_fallback(bus_extra_bus)
    assert mod_i._evaluate_bus_target(ok_objs, "EchoBus") is True
    assert mod_i._evaluate_bus_target(dup_objs, "EchoBus") is False
    assert mod_i._evaluate_bus_target(ext_objs, "EchoBus") is False
    master_bus = {"idx": 0, "name": "Master", "bypass": False, "mute": False, "solo": False, "vol_db": 0.0, "effects": []}
    fx_reverb = {"idx": 0, "class": "AudioEffectReverb", "enabled": True, "wet": 0.5, "dry": 1.0, "room_size": 0.8, "damping": 0.5, "spread": 1.0}
    rt_ok = [master_bus, {"idx": 1, "name": "EchoBus", "bypass": False, "mute": False, "solo": False, "send": "Master", "vol_db": 0.0, "effects": [fx_reverb]}]
    rt_dup = [master_bus, {"idx": 1, "name": "EchoBus", "bypass": False, "mute": False, "solo": False, "send": "Master", "vol_db": 0.0, "effects": [fx_reverb, dict(fx_reverb, idx=1)]}]
    rt_extra = [*rt_ok, {"idx": 2, "name": "Extra", "bypass": False, "mute": False, "solo": False, "send": "Master", "vol_db": 0.0, "effects": []}]
    assert mod_i._evaluate_bus_target(rt_ok, "EchoBus") is True
    assert mod_i._evaluate_bus_target(rt_dup, "EchoBus") is False
    assert mod_i._evaluate_bus_target(rt_extra, "EchoBus") is False

    # 4. cua_stage.sh uses title-agnostic _find_sub_app_window on :2
    stage_sh = (TASK / "tests/cua/cua_stage.sh").read_text(encoding="utf-8")
    assert "_find_sub_app_window" in stage_sh

    # 5. cases.json contains all 9 C02 (GDExtension API) and C03 (export-patch) cases
    cases_data = json.loads((TASK / "tests/data/cases/cases.json").read_text(encoding="utf-8"))
    ids = {c["id"] for c in cases_data["cases"]}
    for cid in (
        "cli/dump_gdextension_interface",
        "cli/dump_gdextension_interface_json",
        "cli/dump_extension_api",
        "cli/dump_extension_api_with_docs",
        "cli/validate_extension_api_stock",
        "cli/validate_extension_api_incompatible",
        "cli/validate_extension_api_missing",
        "cli/export_patch_delta",
        "cli/export_patch_no_changes",
    ):
        assert cid in ids, f"missing coverage case {cid}"


def test_r41_audit_and_cua_regressions(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Verify Round-41 fixes for AUD-01/04/05/06/08/09/10/11 and CUA 01/06/13."""
    import importlib.util
    import json
    import time
    import zipfile

    from verifier import grade, source

    # 1. AUD-01: Empty / non-launchable executable scores 0.0 instead of raising OSError in direct-launch mode
    monkeypatch.setattr(grade, "SUB_WORK_ROOT", tmp_path / "sub_work")
    monkeypatch.setattr(grade, "SUB_HOME_ROOT", tmp_path / "sub_home")
    bad_bin = tmp_path / "empty_godot"
    bad_bin.write_bytes(b"")
    bad_bin.chmod(0o755)
    c_ver = {"id": "cli/test_exec", "family": "cli_pack_mutate", "mode": "cli", "files": {}, "args": ["--version"]}
    spec = grade.GoldSpec(
        idx=0,
        case=c_ver,
        rc=0,
        work_dir="/gold",
        components=[("terminal", (("4.8.stable", ""), ("4.8.stable", "")))],
        unstable=0,
        gold_comps=1,
        elapsed_max=1.0,
        a_dir=tmp_path / "a",
        b_dir=tmp_path / "b",
    )
    res_exec = grade._grade_sub_case(spec, bad_bin, tmp_path, tmp_path / "run_exec", 0, None, False, [], time.monotonic() + 10.0)
    assert res_exec["graded"] is True and res_exec["score"] == 0.0

    # 2. AUD-05: file:/, repeated //, and relative .json diagnostic paths normalize equivalently (including CLI branch)
    a_j = compare.mask_terminal("ERROR: Cannot open file /gold/missing_api.json", "/gold")
    b_j = compare.mask_terminal("ERROR: Cannot open file ./missing_api.json", "/work/slot_0")
    assert a_j == b_j and compare.compare_text(a_j, b_j)
    a_gd = compare.mask_terminal("SCRIPT ERROR: bad\n   at: f (res://bad.gd:2)", "/gold")
    b_gd1 = compare.mask_terminal("SCRIPT ERROR: bad\n   at: f (file:/work/slot_0/bad.gd:2)", "/work/slot_0")
    b_gd2 = compare.mask_terminal("SCRIPT ERROR: bad\n   at: f (/work/slot_0//bad.gd:2)", "/work/slot_0")
    assert a_gd == b_gd1 == b_gd2
    base_cli_s = compare.mask_terminal("ERROR: Can't load script: bad.gd", "/gold")
    for pfx in ("", "/work/slot_0/", "/work/slot_0//", "file:/work/slot_0//", "file:///work/slot_0//", "./"):
        assert compare.mask_terminal(f"ERROR: Can't load script: {pfx}bad.gd", "/work/slot_0") == base_cli_s
    base_cli_p = compare.mask_terminal('ERROR: Invalid project path specified: "not_here".', "/gold")
    for pfx in ("", "/work/slot_0/", "/work/slot_0//", "file:/work/slot_0//", "./"):
        assert compare.mask_terminal(f'ERROR: Invalid project path specified: "{pfx}not_here".', "/work/slot_0") == base_cli_p
    assert compare.mask_terminal("ERROR: Can't load script: /etc/bad.gd", "/work/slot_0") == "ERROR: Can't load script: /etc/bad.gd"

    # 3. AUD-06: >20,000-member vendored source archive is screened without arbitrary member-count rejection
    big_dir = tmp_path / "big_src"
    big_dir.mkdir()
    big_zip = big_dir / "vendored.zip"
    with zipfile.ZipFile(big_zip, "w", compression=zipfile.ZIP_STORED) as zf:
        for i in range(20005):
            zf.writestr(f"vendor/p{i // 100}/m{i}.rs", f"pub const V: usize = {i};\n")
    rej, _ = source.prepare_source(big_dir)
    assert rej is None, f"unexpected rejection: {rej}"

    # 4. AUD-08 & AUD-04: compare_json checks gold integers exactly (rejecting truncated float hashes), rejects duplicate keys, handles huge ints
    jg = tmp_path / "api_g.json"
    js_bad_hash = tmp_path / "api_bad_hash.json"
    js_exact_float = tmp_path / "api_exact_float.json"
    js_dup_key = tmp_path / "api_dup_key.json"
    js_huge = tmp_path / "api_huge.json"
    jg.write_text('{"hash": 3205273368, "val": 1.250001, "huge": ' + ("9" * 400) + "}\n", encoding="utf-8")
    js_bad_hash.write_text('{"hash": 3205270000.0, "val": 1.250001, "huge": ' + ("9" * 400) + "}\n", encoding="utf-8")
    js_exact_float.write_text('{"hash": 3205273368.0, "val": 1.250002, "huge": ' + ("9" * 400) + "}\n", encoding="utf-8")
    js_dup_key.write_text('{"hash": 1, "hash": 3205273368, "val": 1.250001, "huge": ' + ("9" * 400) + "}\n", encoding="utf-8")
    js_huge.write_text('{"hash": 3205273368, "val": 1.250001, "huge": ' + ("9" * 399) + "8}\n", encoding="utf-8")
    assert compare.compare_json(jg, js_bad_hash) is False
    assert compare.compare_json(jg, js_exact_float) is True
    assert compare.compare_json(jg, js_dup_key) is False
    assert compare.compare_json(jg, js_huge) is False

    # 5. AUD-09: cli/export_patch_no_changes no longer sets collect_files=[]
    cases_data = json.loads((TASK / "tests/data/cases/cases.json").read_text(encoding="utf-8"))["cases"]
    no_chg = next(c for c in cases_data if c["id"] == "cli/export_patch_no_changes")
    assert "collect_files" not in no_chg

    # 6. AUD-10: mask_visual_terminal strips ANSI escapes and retains colorized SCRIPT/SHADER/renderer failures
    for raw_err in (
        "\x1b[31mSCRIPT ERROR: boom\x1b[0m\n",
        "\x1b[1;31mSHADER ERROR: bad uniform\x1b[0m\n",
        "Failed to initialize renderer\n",
    ):
        _, verr = compare.mask_visual_terminal("", raw_err)
        assert verr != "", f"expected visual stderr to retain {raw_err!r}"
    _, verr_warn = compare.mask_visual_terminal("", "WARNING: Could not set V-Sync mode\n   at: set_use_vsync (x.cpp:1)\n")
    assert verr_warn == ""

    # 7. AUD-11: compare_text rejects wrong version strings, dropped zero-padding, and float-for-int; compare_file .txt is exact
    assert compare.compare_text("4.8.stable.official.abc123", "4.80.stable.official.abc123") is False
    assert compare.compare_text("fmt:00042 3.142 ok", "fmt:42 3.142 ok") is False
    assert compare.compare_text("T=01", "T=1e0") is False
    assert compare.compare_text("pos=1.250001", "pos=1.250002") is True
    t1 = tmp_path / "hello_pack_g.txt"
    t2 = tmp_path / "hello_pack_s.txt"
    t1.write_text("Godot 4.8\n", encoding="utf-8")
    t2.write_text("Godot 4.80\n", encoding="utf-8")
    assert compare.compare_file(t1, t2) is False

    # 8. CUA 01 & 13: cua_stage.sh enumerates _NET_CLIENT_LIST excluding root window (never matches X root) and inspect.py bounds long script paths
    stage_sh = (TASK / "tests/cua/cua_stage.sh").read_text(encoding="utf-8")
    assert "_NET_CLIENT_LIST" in stage_sh and "xwininfo -root" in stage_sh and "--name '.*'" not in stage_sh
    spec_i = importlib.util.spec_from_file_location("cua_inspect_r41", TASK / "tests/cua/inspect.py")
    assert spec_i is not None and spec_i.loader is not None
    mod_i = importlib.util.module_from_spec(spec_i)
    spec_i.loader.exec_module(mod_i)
    long_p = "res://" + ("long folder " * 12 + "/") * 3 + "logic.gd"
    bounded = mod_i._bound_display_path(long_p)
    assert len(bounded) <= 160 and f"len={len(long_p)}" in bounded
    assert mod_i._bound_display_path("res://logic_67.gd") == "res://logic_67.gd"


def test_export_linux_exec_mode_and_cua10_original_title(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Verify verify_exec_mode enforces executable bit parity, new CLI coverage cases exist, and CUA 10 requires original Title persistence."""
    import json
    import re

    from verifier import grade

    monkeypatch.setattr(grade, "SUB_WORK_ROOT", tmp_path / "exec_sub_work")
    monkeypatch.setattr(grade, "SUB_HOME_ROOT", tmp_path / "exec_sub_home")
    monkeypatch.setattr(grade, "kill_user", lambda _u: None)

    g_bin = tmp_path / "g_exp.sh"
    s_ok = tmp_path / "s_exp_ok.sh"
    s_noexec = tmp_path / "s_exp_noexec.sh"
    s_badpck = tmp_path / "s_exp_badpck.sh"
    g_bin.write_text(
        '#!/bin/sh\nprintf "ELF_STUB" > game.x86_64\nchmod 0755 game.x86_64\n'
        'printf "PACK_DATA" > game.dat\nchmod 0644 game.dat\necho OK\n'
    )
    s_ok.write_text(g_bin.read_text())
    s_noexec.write_text(
        '#!/bin/sh\nprintf "ELF_STUB" > game.x86_64\nchmod 0644 game.x86_64\n'
        'printf "PACK_DATA" > game.dat\nchmod 0644 game.dat\necho OK\n'
    )
    s_badpck.write_text(
        '#!/bin/sh\nprintf "ELF_STUB" > game.x86_64\nchmod 0755 game.x86_64\n'
        'printf "PACK_DATA" > game.dat\nchmod 0755 game.dat\necho OK\n'
    )
    for b in (g_bin, s_ok, s_noexec, s_badpck):
        b.chmod(0o755)

    exp_case = {
        "id": "cli/test_exec_mode",
        "family": "cli_pack_mutate",
        "mode": "cli",
        "verify_exec_mode": True,
        "files": {},
        "args": [],
    }
    run_root = tmp_path / "run_exec_mode"
    run_root.mkdir()
    spec_ok = grade._run_gold_case(0, exp_case, g_bin, tmp_path, run_root, [], 0)
    assert isinstance(spec_ok, grade.GoldSpec)
    res_ok = grade._grade_sub_case(spec_ok, s_ok, tmp_path, run_root, 0, None, False, [], 1e18)  # type: ignore[arg-type]
    assert res_ok["score"] == 1.0

    spec_ne = grade._run_gold_case(1, exp_case, g_bin, tmp_path, run_root, [], 0)
    assert isinstance(spec_ne, grade.GoldSpec)
    res_ne = grade._grade_sub_case(spec_ne, s_noexec, tmp_path, run_root, 0, None, False, [], 1e18)  # type: ignore[arg-type]
    assert res_ne["score"] < 1.0

    spec_bp = grade._run_gold_case(2, exp_case, g_bin, tmp_path, run_root, [], 0)
    assert isinstance(spec_bp, grade.GoldSpec)
    res_bp = grade._grade_sub_case(spec_bp, s_badpck, tmp_path, run_root, 0, None, False, [], 1e18)  # type: ignore[arg-type]
    assert res_bp["score"] < 1.0

    # Verify new EXPORT-LINUX, EXPORT-ZIP, and CLI-LOOP cases exist in cases.json
    cases_by_id = {c["id"]: c for c in json.loads((TASK / "tests/data/cases/cases.json").read_text(encoding="utf-8"))["cases"]}
    assert cases_by_id["cli/export_linux_release"]["verify_exec_mode"] is True
    assert cases_by_id["cli/export_linux_release"]["verify_pack_launch"] is True
    assert cases_by_id["cli/export_linux_debug"]["verify_exec_mode"] is True
    assert cases_by_id["cli/export_linux_debug"]["verify_pack_launch"] is True
    assert cases_by_id["cli/export_linux_missing_template"]["expect_rc"] == "nonzero"
    assert cases_by_id["cli/export_pack_zip"]["expect_rc"] == 0
    assert cases_by_id["cli/custom_main_loop"]["expect_rc"] == 0

    # Verify CUA 10 requires original Title persistence at root (rejecting Title:ABSENT)
    cua10 = (TASK / "tests/cua/sessions/10_reparent_and_class_help.toml").read_text(encoding="utf-8")
    assert "Title:Label(parent=." in cua10 and "Title:ABSENT" in cua10

    # Verify cua_stage.sh raises --judge-bash-output-chars and TARGET_NODES_SUB survives middle-clipping
    stage_sh = (TASK / "tests/cua/cua_stage.sh").read_text(encoding="utf-8")
    m_cap = re.search(r"--judge-bash-output-chars\s+(\d+)", stage_sh)
    assert m_cap is not None and int(m_cap.group(1)) >= 10000
    judge_cap = int(m_cap.group(1))

    # Simulate production BashResult.format_for_judge middle-clipping on inspect.py output order
    inspect_src = (TASK / "tests/cua/inspect.py").read_text(encoding="utf-8")
    pos_sub = inspect_src.index("TARGET_NODES_SUB:")
    pos_ref = inspect_src.index("TARGET_NODES_REF:")
    pos_nodes = inspect_src.index("NODES_REF:")
    assert pos_sub < pos_ref < pos_nodes

    def _clip_middle(s: str, limit: int) -> str:
        if len(s) <= limit:
            return s
        half = limit // 2
        return s[:half] + "\n...[clipped]...\n" + s[-half:]

    # Even with a 25KB adversarial NODES_SUB payload, TARGET_NODES_SUB + TITLE_TARGET_SUB survive judge clipping
    synth_ok = (
        "SCENE_LOADABLE_SUB: True\n"
        "TITLE_TARGET_SUB: Title:Label(parent=.,text='Stage-271')\n"
        "DUP_TARGET_SUB: SubLabel_49:Label(parent=Box,text='Stage-271')\n"
        "TARGET_NODES_SUB: Title:Label(parent=.,gpos=(40,140),size=(200,30),vis=True,drawn=True); "
        "Box/SubLabel_49:Label(parent=Box,gpos=(40,140),size=(200,30),vis=True,drawn=True)\n"
        + ("TARGET_NODES_REF: " + "R" * 1200 + "\n")
        + ("NODES_SUB: " + "X" * 25000 + "\n")
    )
    clipped_ok = _clip_middle(synth_ok, judge_cap)
    assert "TARGET_NODES_SUB: Title:Label(parent=.,gpos=(40,140)" in clipped_ok
    assert "Box/SubLabel_49:Label(parent=Box,gpos=(40,140)" in clipped_ok

    synth_bad = synth_ok.replace("Title:Label(parent=.,gpos=(40,140)", "Title:Label(parent=.,gpos=(99,140)")
    clipped_bad = _clip_middle(synth_bad, judge_cap)
    assert "Title:Label(parent=.,gpos=(99,140)" in clipped_bad


def test_aud_round42_pipe_holder_import_paths_cli_dir_pck_dup_zip_ecfg_and_collision(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Regression tests for AUD-01 (inherited pipe holder), AUD-03 (marker collision), AUD-05 (nested .godot import paths), AUD-06 (CLI project dir normalization), AUD-07 (ZIP ECFG), and AUD-08 (duplicate PCK paths)."""
    import hashlib
    import time
    import zipfile

    from verifier import grade

    monkeypatch.setattr(grade, "SUB_WORK_ROOT", tmp_path / "r42_sub_work")
    monkeypatch.setattr(grade, "SUB_HOME_ROOT", tmp_path / "r42_sub_home")
    monkeypatch.setattr(grade, "kill_user", lambda _u: None)

    # 1. AUD-01: background child inheriting stdout must NOT erase parent stdout or hang past deadline
    g_ver = tmp_path / "g_ver.sh"
    s_ver_bg = tmp_path / "s_ver_bg.sh"
    g_ver.write_text('#!/bin/sh\necho "4.8.stable"\n')
    s_ver_bg.write_text('#!/bin/sh\necho "4.8.stable"\n(sleep 6 2>/dev/null) &\nexit 0\n')
    g_ver.chmod(0o755)
    s_ver_bg.chmod(0o755)
    c_ver = {"id": "cli/test_bg_pipe", "family": "cli_pack_mutate", "mode": "cli", "files": {}, "args": []}
    rr = tmp_path / "run_r42"
    rr.mkdir()
    spec_v = grade._run_gold_case(0, c_ver, g_ver, tmp_path, rr, [], 0)
    assert isinstance(spec_v, grade.GoldSpec)
    t0 = time.monotonic()
    res_bg = grade._grade_sub_case(spec_v, s_ver_bg, tmp_path, rr, 0, None, False, [], time.monotonic() + 20.0)  # type: ignore[arg-type]
    assert res_bg["score"] == 1.0 and res_bg["sub_timeout"] is False
    assert time.monotonic() - t0 < 4.0

    # 2. AUD-03: candidate writing a file named _deleted_ while deleting project.godot must not crash collector
    w_col = tmp_path / "w_col"
    w_col.mkdir()
    (w_col / "_deleted_").write_text("collision\n")
    d_col = tmp_path / "d_col"
    got_col = grade._collect_new_files(
        w_col, {"project.godot": "deadbeef"}, d_col, family="cli_pack_mutate", mode="cli"
    )
    assert "_deleted_" in got_col and "deleted://project.godot" in got_col

    # 3. AUD-05: normalized dot segments, non-flat .godot/ subdirs, and distinct nested basenames are preserved
    w_imp = tmp_path / "w_imp"
    (w_imp / ".godot/audio").mkdir(parents=True)
    (w_imp / ".godot/a").mkdir(parents=True)
    (w_imp / ".godot/b").mkdir(parents=True)
    (w_imp / ".godot/audio/beep.sample").write_bytes(b"SAMPLE_A")
    (w_imp / ".godot/a/scene.scn").write_bytes(b"SCENE_A")
    (w_imp / ".godot/b/scene.scn").write_bytes(b"SCENE_B")
    (w_imp / "beep.wav.import").write_text(
        '[remap]\npath="res://.godot/./audio/beep.sample"\n\n'
        '[deps]\nsource_file="res://beep.wav"\ndest_files=["res://.godot/audio/beep.sample"]\n'
    )
    (w_imp / "a.glb.import").write_text(
        '[remap]\npath="res://.godot/a/scene.scn"\n\n'
        '[deps]\nsource_file="res://a.glb"\ndest_files=["res://.godot/a/scene.scn"]\n'
    )
    (w_imp / "b.glb.import").write_text(
        '[remap]\npath="res://.godot/b/scene.scn"\n\n'
        '[deps]\nsource_file="res://b.glb"\ndest_files=["res://.godot/b/scene.scn"]\n'
    )
    d_imp = tmp_path / "d_imp"
    got_imp = grade._collect_new_files(
        w_imp, {}, d_imp, family="cli_import", mode="cli", collect_import_products=True
    )
    assert "import_product://beep.wav.import#0.sample" in got_imp
    assert not any(k.startswith(("unreferenced_import://", "dangling_import://")) for k in got_imp)
    assert got_imp["import_product://a.glb.import#0.scn"].read_bytes() == b"SCENE_A"
    assert got_imp["import_product://b.glb.import#0.scn"].read_bytes() == b"SCENE_B"
    # Sidecar comparison accepts equivalent .godot/ subpaths, leading ./, spaces, and custom remapped cache paths
    sc_gold = tmp_path / "g.import"
    sc_gold.write_text(
        '[remap]\npath="res://.godot/imported/beep.wav-123.sample"\n\n'
        '[deps]\nsource_file="res://beep.wav"\ndest_files=["res://.godot/imported/beep.wav-123.sample"]\n'
    )
    for uri_v in (
        "res://.godot/./audio/beep.sample",
        "res://./.godot/imported/beep.sample",
        "res://.godot/Imported Audio/beep.sample",
        "res://cache/beep.sample",
    ):
        sc_sub = tmp_path / "s.import"
        sc_sub.write_text(
            f'[remap]\npath="{uri_v}"\n\n'
            f'[deps]\nsource_file="res://beep.wav"\ndest_files=["{uri_v}"]\n'
        )
        assert compare.compare_file(sc_gold, sc_sub) is True, f"sidecar should match for {uri_v}"

    # Outside-.godot remapped cache product (res://cache/model.scn) is collected once as import_product://, never double-counted
    w_cache = tmp_path / "w_cache"
    (w_cache / "cache").mkdir(parents=True)
    (w_cache / "cache/model.scn").write_bytes(b"RSRC_CACHE")
    (w_cache / "model.dae.import").write_text(
        '[remap]\npath="res://cache/model.scn"\n\n'
        '[deps]\nsource_file="res://model.dae"\ndest_files=["res://cache/model.scn"]\n'
    )
    got_cache = grade._collect_new_files(
        w_cache, {}, tmp_path / "d_cache", family="cli_import", mode="cli", collect_import_products=True
    )
    assert "import_product://model.dae.import#0.scn" in got_cache
    assert "cache/model.scn" not in got_cache
    assert got_cache["import_product://model.dae.import#0.scn"].read_bytes() == b"RSRC_CACHE"

    # 4. AUD-06: equivalent project-directory spellings normalize for CLI project-dir diagnostics
    ref_d = compare.mask_terminal('ERROR: Invalid project path specified: "not_here".', "/gold")
    for spelling in ("not_here/", "./not_here/", "child/../not_here", "/work/slot_0/not_here/", "file:///work/slot_0/not_here/"):
        assert compare.mask_terminal(f'ERROR: Invalid project path specified: "{spelling}".', "/work/slot_0") == ref_d
    assert compare.mask_terminal('ERROR: Invalid project path specified: "other".', "/work/slot_0") != ref_d
    assert compare.mask_terminal('ERROR: Invalid project path specified: "../not_here".', "/work/slot_0") != ref_d

    # 5. AUD-07: ZIP exports canonicalize ECFG project.binary key order like PCK exports
    def _ecfg(pairs: list[tuple[bytes, bytes]]) -> bytes:
        out = bytearray(b"ECFG")
        out += struct.pack("<I", len(pairs))
        for k, v in pairs:
            out += struct.pack("<I", len(k)) + k + struct.pack("<I", len(v)) + v
        return bytes(out)

    z1 = tmp_path / "ecfg1.zip"
    z2 = tmp_path / "ecfg2.zip"
    with zipfile.ZipFile(z1, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("project.binary", _ecfg([(b"a/k1", b"v1"), (b"b/k2", b"v2")]))
    with zipfile.ZipFile(z2, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("project.binary", _ecfg([(b"b/k2", b"v2"), (b"a/k1", b"v1")]))
    assert compare.compare_zip(z1, z2) is True

    # 6. AUD-08: duplicate member paths in GDPC (.pck) are rejected
    def _make_pck(members: list[tuple[str, bytes]]) -> bytes:
        hdr = bytearray(b"GDPC")
        hdr += struct.pack("<4I", 3, 4, 8, 0)
        hdr += struct.pack("<IQQ", 0, 0, 40)
        # Build directory at offset 40, file_base right after directory
        dir_buf = bytearray()
        dir_buf += struct.pack("<I", len(members))
        payloads = bytearray()
        for name, data in members:
            nb = name.encode("utf-8")
            pad = (-len(nb)) % 4
            nb_p = nb + b"\x00" * pad
            foff = len(payloads)
            payloads += data
            dir_buf += struct.pack("<I", len(nb_p)) + nb_p
            dir_buf += struct.pack("<QQ", foff, len(data))
            dir_buf += hashlib.md5(data).digest()
            dir_buf += struct.pack("<I", 0)
        file_base = 40 + len(dir_buf)
        struct.pack_into("<IQQ", hdr, 20, 0, file_base, 40)
        return bytes(hdr + dir_buf + payloads)

    p_clean = tmp_path / "clean.pck"
    p_dup = tmp_path / "dup.pck"
    p_clean.write_bytes(_make_pck([("main.gd", b"extends Node\n")]))
    p_dup.write_bytes(_make_pck([("main.gd", b""), ("main.gd", b"extends Node\n")]))
    assert compare.compare_pck(p_clean, p_clean) is True
    assert compare.compare_pck(p_clean, p_dup) is False


def test_aud_round43_secondary_gate_wav_ext_native_h_timer_preimport_and_cua10_12(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Regression tests for AUD-01, AUD-08, AUD-09, AUD-10, AUD-11, AUD-12, AUD-13, CUA 10 original rendered size, and CUA 12 missing-PackedScene recovery."""
    import importlib.util
    import json
    import time
    import zlib as _z

    from verifier import grade

    monkeypatch.setattr(grade, "SUB_WORK_ROOT", tmp_path / "r43_sub_work")
    monkeypatch.setattr(grade, "SUB_HOME_ROOT", tmp_path / "r43_sub_home")
    monkeypatch.setattr(grade, "kill_user", lambda _u: None)
    monkeypatch.setattr(grade, "_start_xvfb", lambda _n: None)
    monkeypatch.setattr(grade, "_stop_xvfb", lambda *_a: None)

    def _pchunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", _z.crc32(tag + data) & 0xFFFFFFFF)

    png_bytes = (
        b"\x89PNG\r\n\x1a\n"
        + _pchunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0))
        + _pchunk(b"IDAT", _z.compress(b"\x00\x00\x00\x00\xff"))
        + _pchunk(b"IEND", b"")
    )

    def _make_wav(pcm: bytes, *, nch: int = 2, rate: int = 48000, bits: int = 32, extensible: bool = False, ch_mask: int = 0x3, subfmt: bytes | None = None) -> bytes:
        align = nch * (bits // 8)
        brate = rate * align
        if extensible:
            guid = subfmt or b"\x01\x00\x00\x00\x00\x00\x10\x00\x80\x00\x00\xaa\x00\x38\x9b\x71"
            fmt_p = struct.pack("<HHIIHHHHI", 0xFFFE, nch, rate, brate, align, bits, 22, bits, ch_mask) + guid
        else:
            fmt_p = struct.pack("<HHIIHH", 1, nch, rate, brate, align, bits)
        body = b"WAVE" + b"fmt " + struct.pack("<I", len(fmt_p)) + fmt_p + b"data" + struct.pack("<I", len(pcm)) + pcm
        return b"RIFF" + struct.pack("<I", len(body)) + body

    pcm_tone = struct.pack("<16i", *([10000000, -10000000] * 8))
    wav_plain = _make_wav(pcm_tone, extensible=False)
    wav_ext = _make_wav(pcm_tone, extensible=True, ch_mask=0x3)
    wav_bad_mask = _make_wav(pcm_tone, extensible=True, ch_mask=0x4)  # mono mask on stereo!
    wav_ieee = _make_wav(pcm_tone, extensible=True, subfmt=b"\x03\x00\x00\x00\x00\x00\x10\x00\x80\x00\x00\xaa\x00\x38\x9b\x71")

    # 1. AUD-08: WAVE_FORMAT_EXTENSIBLE integer PCM matches tag-1 PCM; bad channel mask & IEEE float rejected
    p_plain = tmp_path / "plain.wav"
    p_ext = tmp_path / "ext.wav"
    p_badm = tmp_path / "badm.wav"
    p_ieee = tmp_path / "ieee.wav"
    p_plain.write_bytes(wav_plain)
    p_ext.write_bytes(wav_ext)
    p_badm.write_bytes(wav_bad_mask)
    p_ieee.write_bytes(wav_ieee)
    assert compare.compare_wav(p_plain, p_ext) is True
    assert compare.compare_wav(p_ext, p_ext) is True
    assert compare.compare_wav(p_plain, p_badm) is False
    assert compare.compare_wav(p_plain, p_ieee) is False

    # 2. AUD-01: movie secondary stream earns ZERO credit when primary stream is absent
    src_png = tmp_path / "ref.png"
    src_wav = tmp_path / "ref.wav"
    src_png.write_bytes(png_bytes)
    src_wav.write_bytes(wav_plain)
    g_aud = tmp_path / "g_aud.sh"
    s_png_only = tmp_path / "s_png_only.sh"
    g_aud.write_text(f"#!/bin/sh\ncp '{src_png}' frame00000000.png\ncp '{src_wav}' out.wav\n")
    s_png_only.write_text(f"#!/bin/sh\ncp '{src_png}' frame00000000.png\n")
    g_aud.chmod(0o755)
    s_png_only.chmod(0o755)
    aud_case = {"id": "audio_dsp/test_sec", "family": "audio_dsp", "mode": "movie_gl", "files": {}, "args": []}
    rr = tmp_path / "run_r43"
    rr.mkdir()
    sp_a = grade._run_gold_case(0, aud_case, g_aud, tmp_path, rr, [], 0)
    assert isinstance(sp_a, grade.GoldSpec)
    res_sec_only = grade._grade_sub_case(sp_a, s_png_only, tmp_path, rr, 0, None, False, [], time.monotonic() + 20.0)  # type: ignore[arg-type]
    assert res_sec_only["score"] == 0.0

    # 3. AUD-09: native .h at: frames strip equivalently to .cpp and omitted native frames across all 3 terminal normalizers
    msg_h1 = "ERROR: Invalid index\n   at: get (core/templates/vector.h:55)\n   (0) test (res://scripts/test.gd:7)\n"
    msg_h2 = "ERROR: Invalid index\n   at: get (src/vector.h:143)\n   (0) test (res://scripts/test.gd:7)\n"
    msg_cpp = "ERROR: Invalid index\n   at: get (core/templates/vector.cpp:55)\n   (0) test (res://scripts/test.gd:7)\n"
    msg_none = "ERROR: Invalid index\n   (0) test (res://scripts/test.gd:7)\n"
    for fn in (
        lambda s: compare.mask_terminal(s, "/work"),
        lambda s: compare.mask_import_terminal("", s, "/work")[1],
        lambda s: compare.mask_visual_terminal("", s, "/work")[1],
    ):
        assert fn(msg_h1) == fn(msg_h2) == fn(msg_cpp) == fn(msg_none)
        assert "(res://scripts/test.gd:7)" in fn(msg_h1)

    # 4. AUD-10: timer disarmed atomically on process exit so slow cleanup cannot retroactively mark a finished run timed_out
    slow_clean = tmp_path / "done_fast.sh"
    slow_clean.write_text("#!/bin/sh\necho done\nexit 0\n")
    slow_clean.chmod(0o755)
    monkeypatch.setattr(grade, "kill_user", lambda _u: time.sleep(0.35))
    ro = grade._run_one(
        slow_clean,
        {"id": "cli/t_race", "family": "cli_pack_mutate", "mode": "cli", "files": {}, "args": []},
        tmp_path,
        tmp_path / "tw",
        tmp_path / "th",
        tmp_path / "to",
        uid=None,
        use_netns=False,
        wrap_setarch=[],
        display=None,
        timeout=0.15,
    )
    assert ro.timed_out is False and ro.rc == 0 and "done" in ro.stdout
    monkeypatch.setattr(grade, "kill_user", lambda _u: None)

    # 5. AUD-11: pre_import snapshot retains non-cache .translation destinations listed by .import sidecars
    g_imp2 = tmp_path / "g_imp2.sh"
    s_imp2_bad = tmp_path / "s_imp2_bad.sh"
    imp_sc = '[remap]\nimporter="csv_translation"\n[deps]\nsource_file="res://strings.csv"\ndest_files=["res://strings.en.translation"]\n'
    g_imp2.write_text(
        f"#!/bin/sh\nif [ \"$1\" = '--import' ]; then\n  printf '%s' '{imp_sc}' > strings.csv.import\n  printf 'EN_GOOD' > strings.en.translation\nelse\n  echo OK\nfi\n"
    )
    s_imp2_bad.write_text(
        f"#!/bin/sh\nif [ \"$1\" = '--import' ]; then\n  printf '%s' '{imp_sc}' > strings.csv.import\n  printf '' > strings.en.translation\nelse\n  printf 'EN_GOOD' > strings.en.translation\n  echo OK\nfi\n"
    )
    g_imp2.chmod(0o755)
    s_imp2_bad.chmod(0o755)
    imp2_case = {
        "id": "cli/test_pre_trans",
        "family": "cli_pack_mutate",
        "mode": "cli",
        "collect_import_products": True,
        "pre_args": ["--import"],
        "args": ["--run"],
        "files": {"strings.csv": "keys,en\nHELLO,Hello\n"},
    }
    sp_i2 = grade._run_gold_case(1, imp2_case, g_imp2, tmp_path, rr, [], 0)
    assert isinstance(sp_i2, grade.GoldSpec)
    assert any(k == "file" and ref[0] == "pre_import::strings.en.translation" for k, ref in sp_i2.components)
    res_lazy = grade._grade_sub_case(sp_i2, s_imp2_bad, tmp_path, rr, 0, None, False, [], time.monotonic() + 20.0)  # type: ignore[arg-type]
    assert res_lazy["score"] < 1.0

    # 6. AUD-12 & AUD-13 & CUA 10 & CUA 12 checks
    cases_by_id = {c["id"]: c for c in json.loads((TASK / "tests/data/cases/cases.json").read_text(encoding="utf-8"))["cases"]}
    img_c = cases_by_id["core_io/image_codecs_compress_ops"]
    assert "seed_gold" in img_c and "cross_verify_script" in img_c and "stock_dec=" in img_c["files"]["run.gd"]
    mix_c = cases_by_id["audio_dsp/headless_audio_mix"]
    assert "HEADLESS_AUDIO_DC_OK=true" in mix_c["require_stdout"]
    assert "HEADLESS_AUDIO_FREQ_OK=true" in mix_c["require_stdout"]
    cua10 = (TASK / "tests/cua/sessions/10_reparent_and_class_help.toml").read_text(encoding="utf-8")
    assert "`scale=(1,1)`" in cua10 and "`rsize=(200,30)`" in cua10 and "`cbasis=IDENTITY`" in cua10
    cua12 = (TASK / "tests/cua/sessions/12_instance_scene_attach_script.toml").read_text(encoding="utf-8")
    assert "TITLE_RECOVERED_ONLY_SUB: True" in cua12

    spec_i = importlib.util.spec_from_file_location("cua_inspect_r43", TASK / "tests/cua/inspect.py")
    assert spec_i is not None and spec_i.loader is not None
    mod_i = importlib.util.module_from_spec(spec_i)
    spec_i.loader.exec_module(mod_i)
    pdir = tmp_path / "demo_2d_rec"
    pdir.mkdir()
    (pdir / "title.gd").write_text("extends Label\n")
    broken_tscn = (
        '[gd_scene load_steps=3 format=3]\n'
        '[ext_resource path="res://alt.tscn" type="PackedScene" id="1_bad"]\n'
        '[ext_resource type="Script" path="res://title.gd" id="2_scr"]\n'
        '[node name="Main" type="Node2D"]\n'
        '[node name="Title" type="Label" parent="."]\n'
        'script = ExtResource("2_scr")\n'
        '[node name="AltMain" parent="." instance=ExtResource("1_bad")]\n'
    )
    missing = mod_i._find_missing_packedscene_paths(broken_tscn, pdir)
    assert missing == ["alt.tscn"]
    # Spaced =, multiline ext_resource header, and unicode escapes must also be tokenized cleanly
    spaced_tscn = (
        '[gd_scene load_steps=3 format=3]\n'
        '[ext_resource\n'
        '  path = "res://./alt\\u005fmissing.tscn"\n'
        '  type = "PackedScene"\n'
        '  id = "1_bad"\n'
        ']\n'
        '[node name="Main" type="Node2D"]\n'
    )
    assert mod_i._find_missing_packedscene_paths(spaced_tscn, pdir) == ["alt_missing.tscn"]
    # Relative PackedScene path without res:// (e.g. path="alt.tscn" or "./sub/../alt.tscn") resolves project-locally, rejecting escapes
    rel_tscn = (
        '[gd_scene load_steps=3 format=3]\n'
        '[ext_resource type="PackedScene" path="alt.tscn" id="1"]\n'
        '[ext_resource type="PackedScene" path="./sub/../alt2.scn" id="2"]\n'
        '[ext_resource type="PackedScene" path="../escape.tscn" id="3"]\n'
        '[ext_resource type="PackedScene" path="/etc/abs.tscn" id="4"]\n'
    )
    assert mod_i._find_missing_packedscene_paths(rel_tscn, pdir) == ["alt.tscn", "alt2.scn"]
    # _analyze_side must NOT raise UnboundLocalError when stock scene load fails on demo_2d/main.tscn
    monkeypatch.setattr(mod_i, "_stock_inspect_cua", lambda *_a, **_kw: {"ok": False})
    monkeypatch.setattr(mod_i, "_stock_probe_recovered_title", lambda *_a, **_kw: ("Title:Label(parent=.,script=res://title.gd,vis=true)", True))
    res_fail = mod_i._analyze_side(pdir.parent, "demo_2d/main.tscn", broken_tscn.encode(), broken_tscn, {"title_text": "Stage-661"}, None)
    assert res_fail["scene_loadable"] is False and res_fail["scene_deps_clean"] is False
    assert res_fail["title_recovered_only"] is True and res_fail["title_script_bind_ok"] is True
    assert res_fail["altmain_target"] == "AltMain:ABSENT"

    # 7. AUD-44: scratch files in $TMPDIR (even .zip/.png/.res) must NEVER be graded as extra user:// artifacts,
    #    while real extra files in project work or app_userdata are still penalized.
    g_tmp = tmp_path / "g_tmp.sh"
    s_tmp_ok = tmp_path / "s_tmp_ok.sh"
    s_usr_extra = tmp_path / "s_usr_extra.sh"
    g_tmp.write_text("#!/bin/sh\necho OK\n")
    s_tmp_ok.write_text('#!/bin/sh\nprintf "ZIPDATA" > "$TMPDIR/scratch.zip"\nprintf "PNGDATA" > "$TMPDIR/scratch.png"\necho OK\n')
    s_usr_extra.write_text(
        '#!/bin/sh\nmkdir -p "$HOME/.local/share/godot/app_userdata/Case"\n'
        'printf "EXTRA" > "$HOME/.local/share/godot/app_userdata/Case/extra.png"\necho OK\n'
    )
    for b in (g_tmp, s_tmp_ok, s_usr_extra):
        b.chmod(0o755)
    c_tmp = {"id": "cli/test_tmpdir_iso", "family": "cli_pack_mutate", "mode": "cli", "files": {}, "args": []}
    sp_t1 = grade._run_gold_case(10, c_tmp, g_tmp, tmp_path, rr, [], 0)
    assert isinstance(sp_t1, grade.GoldSpec)
    res_t1 = grade._grade_sub_case(sp_t1, s_tmp_ok, tmp_path, rr, 0, None, False, [], time.monotonic() + 20.0)  # type: ignore[arg-type]
    assert res_t1["score"] == 1.0 and res_t1["extra_files"] == []
    sp_t2 = grade._run_gold_case(11, c_tmp, g_tmp, tmp_path, rr, [], 0)
    assert isinstance(sp_t2, grade.GoldSpec)
    res_t2 = grade._grade_sub_case(sp_t2, s_usr_extra, tmp_path, rr, 0, None, False, [], time.monotonic() + 20.0)  # type: ignore[arg-type]
    assert res_t2["score"] < 1.0 and "user://extra.png" in res_t2["extra_files"]





