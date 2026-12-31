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
    assert list(got_audio.keys()) == ["frame.wav"]
    assert list(got_vis.keys()) == ["frame00000000.png"]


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
    assert any(k == "file" and r[0] == "user://Case/bundle.scn" for k, r in spec_u.components)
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
    assert "has_remap" in mod._CUA_CHECK_SIGNAL_GD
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
    assert "rc = proc.wait()" in build_src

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
    assert 'FileAccess.file_exists(exp_sc + ".import")' in mod._CUA_STOCK_INSPECT_GD
    assert 'if rks == "path":' in mod._CUA_STOCK_INSPECT_GD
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
