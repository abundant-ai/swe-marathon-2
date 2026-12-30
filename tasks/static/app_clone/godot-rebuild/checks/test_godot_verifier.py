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

    # Swapping a second sub_resource reference must still fail
    gold2 = gold.replace(
        '[sub_resource type="BoxMesh" id="BoxMesh_99xyz"]\n',
        '[sub_resource type="BoxMesh" id="BoxMesh_1"]\n[sub_resource type="BoxMesh" id="BoxMesh_2"]\n',
    ).replace('mesh = SubResource("BoxMesh_99xyz")', 'mesh = SubResource("BoxMesh_2")')
    sub2_wrong = sub.replace(
        '[sub_resource type="BoxMesh" id="1"]\n',
        '[sub_resource type="BoxMesh" id="1"]\n[sub_resource type="BoxMesh" id="2"]\n',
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
