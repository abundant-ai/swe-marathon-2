"""Unit tests for solidcraft-rebuild verifier, comparators, source screening, and isolation."""
from __future__ import annotations

import concurrent.futures
import json
import os
import queue
import sys
import threading
import time
import zipfile
from pathlib import Path

import pytest

TASK_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TASK_ROOT / "tests"))

from verifier.compare import (
    _validate_ico_container,
    _validate_pdf_container,
    _validate_png_container,
    _validate_usdz_package,
    compare_dxf,
    compare_gltf,
    compare_json,
    compare_json_lines,
    compare_output_file,
    compare_svg,
    compare_text,
    compare_urdf,
    validate_step_file,
)
from verifier.contracts import EvaluationError
from verifier.grade import (
    _perf_score,
    _stage_case_inputs,
    _verify_export_byte_reports,
    _verify_urdf_mesh_sidecars,
    stage_regular_file_safe,
    validate_manifest,
)
from verifier.runner import CHECKS, compute_reward
from verifier.source import fingerprint, prepare_source


def test_registered_checks_and_prerequisites() -> None:
    names = [c[0] for c in CHECKS]
    assert names == ["build", "cases", "gui_rubric"]
    reqs = {c[0]: c[2] for c in CHECKS}
    assert reqs["build"] == ()
    assert reqs["cases"] == ("build",)
    assert reqs["gui_rubric"] == ("build",)


def test_reward_ramp_boundaries() -> None:
    assert compute_reward(0.0, 0.0) == (0.0, 0.0)
    assert compute_reward(0.90, 0.90) == (pytest.approx(0.90), 0.0)
    raw95, rew95 = compute_reward(0.95, 0.95)
    assert raw95 == pytest.approx(0.95)
    assert rew95 == pytest.approx(0.5)
    assert compute_reward(1.0, 1.0) == (1.0, 1.0)
    with pytest.raises(EvaluationError):
        compute_reward(float("nan"), 0.5)
    with pytest.raises(EvaluationError):
        compute_reward(0.5, 1.1)


def test_json_comparator_volatile_and_bool_strictness() -> None:
    a = '{"ok": true, "ms": 1.23, "boolean_ms": 0.4, "volume_mm3": 24000.001, "path": "/run/a/out.step"}'
    b = '{"ok": true, "ms": 9.87, "boolean_ms": 2.1, "volume_mm3": 24000.002, "path": "/work/b/out.step"}'
    assert compare_json(a, b, ("/run/a",), ("/work/b",))
    # bool != int must be strictly distinguished
    assert not compare_json('{"ok": true}', '{"ok": 1}')
    assert not compare_json('{"ok": false}', '{"ok": 0}')


def test_ndjson_jsonrpc_stream_key_order_independent_and_strict() -> None:
    a = '{"jsonrpc":"2.0","id":1,"result":{"a":1,"b":2}}\n{"jsonrpc":"2.0","id":2,"result":{"ok":true,"ms":1.1}}\n'
    b = '{"id":1,"result":{"b":2,"a":1},"jsonrpc":"2.0"}\n{"result":{"ms":9.9,"ok":true},"jsonrpc":"2.0","id":2}\n'
    parsed, matched = compare_json_lines(a, b)
    assert parsed and matched
    # Non-matching JSON-RPC ID (even close float 1.00005 vs int 1) must be strictly rejected
    b_bad_id = '{"id":1.00005,"result":{"b":2,"a":1},"jsonrpc":"2.0"}\n{"result":{"ms":9.9,"ok":true},"jsonrpc":"2.0","id":2}\n'
    parsed_id, matched_id = compare_json_lines(a, b_bad_id)
    assert parsed_id and not matched_id
    # Non-standard NaN token (even in a volatile field) must be rejected strictly
    b_nan = '{"id":1,"result":{"b":2,"a":1},"jsonrpc":"2.0"}\n{"result":{"ms":NaN,"ok":true},"jsonrpc":"2.0","id":2}\n'
    parsed_nan, matched_nan = compare_json_lines(a, b_nan)
    assert parsed_nan and not matched_nan


def test_dxf_structural_comparator_ignores_handles_but_enforces_units_and_geometry() -> None:
    dxf_a = (
        "0\nSECTION\n2\nHEADER\n9\n$INSUNITS\n70\n4\n0\nENDSEC\n"
        "0\nSECTION\n2\nENTITIES\n0\nLINE\n5\n1A\n8\n0\n10\n0.0\n20\n0.0\n11\n100.0\n21\n0.0\n"
        "0\nCIRCLE\n5\n1B\n8\n0\n10\n50.0\n20\n25.0\n40\n5.0\n0\nENDSEC\n0\nEOF\n"
    )
    # Different handles (5 -> FF, FE) and reversed entity order -> MUST match!
    dxf_b = (
        "0\nSECTION\n2\nHEADER\n9\n$INSUNITS\n70\n4\n0\nENDSEC\n"
        "0\nSECTION\n2\nENTITIES\n0\nCIRCLE\n5\nFE\n8\n0\n10\n50.0001\n20\n25.0\n40\n5.0\n"
        "0\nLINE\n5\nFF\n8\n0\n10\n0.0\n20\n0.0\n11\n100.0\n21\n0.0\n0\nENDSEC\n0\nEOF\n"
    )
    ok, _why, _info = compare_dxf(dxf_a, dxf_b)
    assert ok

    # Wrong $INSUNITS (1 = inches vs 4 = mm) -> MUST fail
    dxf_wrong_units = dxf_b.replace("$INSUNITS\n70\n4", "$INSUNITS\n70\n1")
    ok_u, _why_u, _ = compare_dxf(dxf_a, dxf_wrong_units)
    assert not ok_u

    # Shifted geometry -> MUST fail
    dxf_shifted = dxf_b.replace("11\n100.0", "11\n105.0")
    ok_g, _why_g, _ = compare_dxf(dxf_a, dxf_shifted)
    assert not ok_g

    # Odd trailing line after EOF -> MUST fail
    ok_odd, _why_odd, _ = compare_dxf(dxf_a, dxf_b + "STRAY\n")
    assert not ok_odd

    # TABLES LAYER visibility off (negative color -7 vs 7) -> MUST fail
    dxf_vis_on = (
        "0\nSECTION\n2\nTABLES\n0\nTABLE\n2\nLAYER\n0\nLAYER\n2\nOUTLINE\n70\n0\n62\n7\n0\nENDTAB\n0\nENDSEC\n"
        + dxf_a
    )
    dxf_vis_off = dxf_vis_on.replace("62\n7\n", "62\n-7\n")
    assert compare_dxf(dxf_vis_on, dxf_vis_on)[0]
    assert not compare_dxf(dxf_vis_on, dxf_vis_off)[0]


def test_urdf_semantic_comparator_ignores_xml_formatting_and_attr_order() -> None:
    u1 = (
        '<?xml version="1.0"?>\n'
        '<robot name="mount">\n'
        '  <link name="base">\n'
        '    <inertial><origin xyz="0.0 0.0 0.0" rpy="0 0 0"/><mass value="1.25"/></inertial>\n'
        '    <visual><geometry><mesh filename="meshes/base.stl" scale="0.001 0.001 0.001"/></geometry></visual>\n'
        '  </link>\n'
        '</robot>\n'
    )
    # Different indentation (tabs), attribute order, float formatting -> MUST match
    u2 = (
        '<robot name="mount">\n\t<link name="base">\n'
        '\t\t<inertial><origin rpy="0.0 0.0 0.0" xyz="0 0 0"/><mass value="1.2500"/></inertial>\n'
        '\t\t<visual><geometry><mesh scale="0.0010 0.001 0.001" filename="meshes/base.stl"/></geometry></visual>\n'
        '\t</link></robot>'
    )
    assert compare_urdf(u1, u2)[0]
    # Wrong mass or wrong mesh filename -> MUST fail
    assert not compare_urdf(u1, u2.replace("1.2500", "2.5000"))[0]
    assert not compare_urdf(u1, u2.replace("meshes/base.stl", "meshes/other.stl"))[0]


def test_svg_semantic_comparator_ignores_tag_whitespace_attr_order_and_data_object() -> None:
    s1 = '<svg xmlns="http://www.w3.org/2000/svg" width="297mm" height="210mm"><g data-object="15726947020584075601"><circle cx="10" cy="20" r="5"/><path d="M 0 0 L 10.0 20.000"/><text>ALL DIMS IN MM</text></g></svg>'
    s2 = '<svg height="210.0mm" width="297.0mm" xmlns="http://www.w3.org/2000/svg" >\n  <g data-object="567118838807202860"><circle r="5.0" cy="20.000" cx="10.0" /><path d="M0,0 L10 20"/><text>ALL DIMS IN MM</text></g>\n</svg>'
    assert compare_svg(s1, s2)[0]
    # Non-SVG namespace or missing xmlns must fail
    s_no_ns = '<svg width="297mm" height="210mm"><g><circle cx="10" cy="20" r="5"/></g></svg>'
    assert not compare_svg(s1, s_no_ns)[0]
    # Meaningful text or geometry difference must fail
    assert not compare_svg(s1, s2.replace("ALL DIMS IN MM", "ALL DIMS IN IN"))[0]
    assert not compare_svg(s1, s2.replace('cx="10.0"', 'cx="99.0"'))[0]
    # Stray invalid punctuation inside geometry attributes must be rejected
    ok_bad, why_bad = compare_svg(s1, s2.replace('d="M0,0 L10 20"', 'd="M0,0 @ L10 20"'))
    assert not ok_bad and "invalid_geom_attr:d:" in why_bad and "'@'" in why_bad


def test_text_comparator_masks_paths_and_ports() -> None:
    a = "connected 127.0.0.1:18234 --control 27726 at /run/a/part.sc\nCompiled hello-box 0.1.0 into the plugin cache in 0.14 s"
    b = "connected 127.0.0.1:29991 --control 30010 at /work/b/part.sc\nCompiled hello-box 0.1.0 into the plugin cache in 0.39 s"
    assert compare_text(a, b, ("/run/a",), ("/work/b",))


def test_mcp_embedded_json_text_strips_volatile_and_uses_numeric_tol() -> None:
    r1 = json.dumps({"jsonrpc": "2.0", "id": 2, "result": {"content": [{"type": "text", "text": json.dumps({"ms": 1.23, "area_mm2": 5200.00001, "body": "Body1"})}]}})
    r2 = json.dumps({"jsonrpc": "2.0", "id": 2, "result": {"content": [{"type": "text", "text": json.dumps({"body": "Body1", "area_mm2": 5200.00002, "ms": 98.76})}]}})
    assert compare_json(r1, r2)
    r_bad = json.dumps({"jsonrpc": "2.0", "id": 2, "result": {"content": [{"type": "text", "text": json.dumps({"body": "Body1", "area_mm2": 9999.0, "ms": 1.0})}]}})
    assert not compare_json(r1, r_bad)


def test_usdz_package_validator(tmp_path: Path) -> None:
    good = tmp_path / "good.usdz"
    with zipfile.ZipFile(good, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("scene.usda", "#usda 1.0\n")
    ok, _ = _validate_usdz_package(good)
    assert ok

    bad_comp = tmp_path / "deflated.usdz"
    with zipfile.ZipFile(bad_comp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("scene.usda", "#usda 1.0\n")
    ok_c, _ = _validate_usdz_package(bad_comp)
    assert not ok_c

    bad_empty = tmp_path / "nou.usdz"
    with zipfile.ZipFile(bad_empty, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("readme.txt", "hi")
    ok_e, _ = _validate_usdz_package(bad_empty)
    assert not ok_e


def test_prepare_source_distinguishes_external_vs_local_cargo_lock(tmp_path: Path) -> None:
    # External forbidden crate MUST be rejected
    lock = tmp_path / "Cargo.lock"
    lock.write_text(
        '[[package]]\nname = "solidcore-kernel"\nversion = "1.0.1"\nsource = "registry+https://github.com/rust-lang/crates.io-index"\n',
        encoding="utf-8",
    )
    rej, deleted = prepare_source(tmp_path)
    assert rej is not None and "solidcore-kernel" in rej and deleted == 0

    # Local clean-room workspace member without `source =` must NOT be falsely rejected by name alone
    lock.write_text('[[package]]\nname = "solidcore-local-cleanroom"\nversion = "0.1.0"\n', encoding="utf-8")
    rej_local, _ = prepare_source(tmp_path)
    assert rej_local is None

    # Clean Cargo.lock with allowed crates + prebuilt ELF deleted
    lock.write_text('[[package]]\nname = "serde"\nversion = "1.0.0"\nsource = "registry+x"\n', encoding="utf-8")
    fake_elf = tmp_path / "prebuilt"
    fake_elf.write_bytes(b"\x7fELF\x02\x01\x01\x00" + b"\x00" * 32)
    rej2, deleted2 = prepare_source(tmp_path)
    assert rej2 is None and deleted2 == 1 and not fake_elf.exists()


def test_fingerprint_ignores_comments_and_whitespace() -> None:
    body = " ".join(f"let v{i}: f64 = {i}.0;" for i in range(60))
    src1 = f"// header comment\nfn foo() {{\n  {body}\n}}\n".encode()
    src2 = f"/* different comment */\nfn   foo(){{{body}}}".encode()
    fp1 = fingerprint(src1)
    fp2 = fingerprint(src2)
    assert fp1 is not None and fp1 == fp2


def test_stage_regular_file_safe_rejects_symlinks_and_traversal(tmp_path: Path) -> None:
    root = tmp_path / "sub"
    root.mkdir()
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP_SECRET", encoding="utf-8")
    (root / "good.txt").write_text("hello", encoding="utf-8")
    os.symlink(secret, root / "link.txt")
    (root / "subd").mkdir()
    os.symlink(tmp_path, root / "subd" / "escape")

    dest = tmp_path / "out"
    ok, _ = stage_regular_file_safe(root, "good.txt", dest / "good.txt")
    assert ok and (dest / "good.txt").read_text() == "hello"

    assert not stage_regular_file_safe(root, "link.txt", dest / "link.txt")[0]
    assert not stage_regular_file_safe(root, "subd/escape/secret.txt", dest / "esc.txt")[0]
    assert not stage_regular_file_safe(root, "../secret.txt", dest / "dd.txt")[0]


def test_validate_manifest_fails_closed_on_missing_or_extra_cases(tmp_path: Path) -> None:
    cdir = tmp_path / "fam_a" / "c1"
    cdir.mkdir(parents=True)
    (cdir / "case.json").write_text(json.dumps({"family": "fam_a", "id": "c1", "kind": "cli", "args": []}))
    (tmp_path / "manifest.json").write_text(json.dumps({"total": 1, "families": {"fam_a": 1}}))
    loaded = validate_manifest(tmp_path)
    assert len(loaded) == 1

    # Missing case vs manifest must fail closed
    (tmp_path / "manifest.json").write_text(json.dumps({"total": 2, "families": {"fam_a": 2}}))
    with pytest.raises(EvaluationError):
        validate_manifest(tmp_path)


def test_stage_case_inputs_only_exposes_referenced_assets(tmp_path: Path) -> None:
    src_case = tmp_path / "data/cases/f/c1"
    src_case.mkdir(parents=True)
    (src_case / "case.json").write_text('{"secret_meta": true}')
    (src_case / "part.json").write_text('[{"command": "solid.box"}]')

    src_assets = tmp_path / "data/assets"
    (src_assets / "used").mkdir(parents=True)
    (src_assets / "used/a.step").write_text("STEP")
    (src_assets / "unselected").mkdir(parents=True)
    (src_assets / "unselected/other.step").write_text("PRIVATE")

    spec = {"args": ["eval", "{ASSETS_DIR}/used/a.step"], "script": ""}
    staged_case, staged_assets = _stage_case_inputs(spec, src_case, src_assets, tmp_path / "stage", uid=None)
    assert (staged_case / "part.json").is_file()
    assert not (staged_case / "case.json").exists()
    assert (staged_assets / "used/a.step").is_file()
    assert not (staged_assets / "unselected").exists()


def test_stage_case_inputs_resolves_transitive_recipe_bases(tmp_path: Path) -> None:
    src_case = tmp_path / "data/cases/kc/b1"
    src_case.mkdir(parents=True)
    (src_case / "case.json").write_text('{"id": "b1"}')

    src_assets = tmp_path / "data/assets"
    base0 = src_assets / "tests/kernel-cases/ladder/01-primitives/001-box"
    base1 = src_assets / "tests/kernel-cases/ladder/02-booleans/020-part"
    unrelated = src_assets / "tests/kernel-cases/ladder/02-booleans/999-secret"
    for d in (base0, base1, unrelated):
        d.mkdir(parents=True)
    (base0 / "recipe.json").write_text('{"steps": [{"command": "solid.box"}]}')
    (base1 / "recipe.json").write_text('{"base": "../../01-primitives/001-box", "steps": []}')
    (unrelated / "recipe.json").write_text('{"steps": []}')

    spec = {"args": ["kernel-case", "{ASSETS_DIR}/tests/kernel-cases/ladder/02-booleans/020-part"], "script": ""}
    _, staged_assets = _stage_case_inputs(spec, src_case, src_assets, tmp_path / "stage_kc", uid=None)
    assert (staged_assets / "tests/kernel-cases/ladder/02-booleans/020-part/recipe.json").is_file()
    assert (staged_assets / "tests/kernel-cases/ladder/01-primitives/001-box/recipe.json").is_file()
    assert not (staged_assets / "tests/kernel-cases/ladder/02-booleans/999-secret").exists()


def test_exclusive_uid_pool_no_overlap_under_mixed_durations() -> None:
    pool: queue.Queue[int] = queue.Queue()
    for u in (10001, 10003, 10004, 10005):
        pool.put(u)
    active: set[int] = set()
    lock = threading.Lock()
    collisions = 0

    def worker(dur: float) -> None:
        nonlocal collisions
        u = pool.get()
        try:
            with lock:
                if u in active:
                    collisions += 1
                active.add(u)
            time.sleep(dur)
        finally:
            with lock:
                active.discard(u)
            pool.put(u)

    durations = [0.08, 0.01, 0.01, 0.01, 0.01, 0.05, 0.01, 0.01]
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        list(ex.map(worker, durations))
    assert collisions == 0


def test_perf_score_relative_budget() -> None:
    assert _perf_score(1.0, 2.5) == 1.0
    assert _perf_score(1.0, 4.0) == 1.0
    assert 0.0 < _perf_score(1.0, 8.0) < 1.0
    assert _perf_score(1.0, 15.0) == 0.0


def test_png_and_ico_container_validation_rejects_spoofing(tmp_path: Path) -> None:
    bmp = tmp_path / "fake.png"
    bmp.write_bytes(b"BM" + b"\x00" * 64)
    assert not _validate_png_container(bmp)[0]

    # Minimal valid PNG container (IHDR + IEND)
    png_bytes = (
        b"\x89PNG\r\n\x1a\n"
        + (13).to_bytes(4, "big") + b"IHDR" + (1).to_bytes(4, "big") + (1).to_bytes(4, "big") + b"\x08\x02\x00\x00\x00" + b"\x00\x00\x00\x00"
        + (0).to_bytes(4, "big") + b"IEND" + b"\x00\x00\x00\x00"
    )
    good_png = tmp_path / "good.png"
    good_png.write_bytes(png_bytes)
    assert _validate_png_container(good_png)[0]
    # Raw PNG masquerading as ICO must be rejected
    assert not _validate_ico_container(good_png)[0]

    # Valid 1-frame ICO header wrapping the PNG
    ico = tmp_path / "good.ico"
    header = (0).to_bytes(2, "little") + (1).to_bytes(2, "little") + (1).to_bytes(2, "little")
    entry = bytes([1, 1, 0, 0]) + (1).to_bytes(2, "little") + (32).to_bytes(2, "little") + len(png_bytes).to_bytes(4, "little") + (22).to_bytes(4, "little")
    ico.write_bytes(header + entry + png_bytes)
    assert _validate_ico_container(ico)[0]


def test_mcp_text_content_rejects_object_valued_text() -> None:
    valid = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": '{"ok": true}'}]}})
    invalid_obj = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": {"ok": True}}]}})
    assert not compare_json(valid, invalid_obj)
    is_nd, ok_nd = compare_json_lines(valid, invalid_obj)
    assert is_nd and not ok_nd


def test_dxf_strict_sections_line_direction_optional_z_tolerance_and_visibility() -> None:
    base = (
        "0\nSECTION\n2\nHEADER\n9\n$INSUNITS\n70\n4\n0\nENDSEC\n"
        "0\nSECTION\n2\nENTITIES\n"
        "0\nLINE\n8\nOUTLINE\n10\n9.999\n20\n0.0\n30\n0.0\n11\n90.0\n21\n0.0\n31\n0.0\n"
        "0\nLINE\n8\nOUTLINE\n10\n20.0\n20\n10.0\n30\n0.0\n11\n20.0\n21\n50.0\n31\n0.0\n"
        "0\nENDSEC\n0\nEOF\n"
    )
    # 1) Equivalent reversed segment + 9.999->10.000 (within tol, flips lexical sort) + omitted Z=0 -> MUST PASS
    equiv = (
        "0\nSECTION\n2\nHEADER\n9\n$INSUNITS\n70\n4\n0\nENDSEC\n"
        "0\nSECTION\n2\nENTITIES\n"
        "0\nLINE\n8\nOUTLINE\n10\n90.0\n20\n0.0\n11\n10.0\n21\n0.0\n"
        "0\nLINE\n8\nOUTLINE\n10\n20.0\n20\n50.0\n11\n20.0\n21\n10.0\n"
        "0\nENDSEC\n0\nEOF\n"
    )
    assert compare_dxf(base, equiv)[0]
    # 2) Missing ENDSEC before ENTITIES or EOF -> MUST FAIL
    assert not compare_dxf(base, base.replace("0\nENDSEC\n0\nSECTION\n2\nENTITIES", "0\nSECTION\n2\nENTITIES"))[0]
    assert not compare_dxf(base, base.replace("0\nENDSEC\n", ""))[0]
    # 3) Hidden entity (group 60 = 1) vs visible (default 0) -> MUST FAIL
    hidden = base.replace("8\nOUTLINE\n10\n9.999", "8\nOUTLINE\n60\n1\n10\n9.999")
    assert not compare_dxf(base, hidden)[0]


def test_svg_canonical_path_and_tail_text() -> None:
    s1 = '<svg xmlns="http://www.w3.org/2000/svg"><path d="M10 10 L90 10 L90 90 Z"/><text><tspan>R</tspan>25 mm</text></svg>'
    s2 = '<svg xmlns="http://www.w3.org/2000/svg"><path d="M10 10 L90 10 90 90 z"/><text><tspan>R</tspan>25 mm</text></svg>'
    assert compare_svg(s1, s2)[0]
    # Missing tail text after <tspan> must fail
    s_no_tail = '<svg xmlns="http://www.w3.org/2000/svg"><path d="M10 10 L90 10 90 90 z"/><text><tspan>R</tspan></text></svg>'
    assert not compare_svg(s1, s_no_tail)[0]


def test_generated_id_uniqueness_and_png_bytes_and_huge_int() -> None:
    a = json.dumps({"id": "aaaaaaaaaaaaa", "parent": "bbbbbbbbbbbbb", "path": "sheet.png", "bytes": 15054})
    b_ok = json.dumps({"id": "ccccccccccccc", "parent": "ddddddddddddd", "path": "sheet.png", "bytes": 4416})
    b_dup = json.dumps({"id": "ccccccccccccc", "parent": "ccccccccccccc", "path": "sheet.png", "bytes": 4416})
    b_zero = json.dumps({"id": "ccccccccccccc", "parent": "ddddddddddddd", "path": "sheet.png", "bytes": 0})
    assert compare_json(a, b_ok)
    assert not compare_json(a, b_dup)
    assert not compare_json(a, b_zero)
    # Huge integer must not raise OverflowError
    assert not compare_json('{"v": 1}', json.dumps({"v": 10**400}))


def test_urdf_rejects_numeric_coerced_undefined_link_ref() -> None:
    u_good = '<robot name="r"><link name="1"/><link name="2"/><joint name="j" type="fixed"><parent link="1"/><child link="2"/></joint></robot>'
    u_bad = '<robot name="r"><link name="1"/><link name="2"/><joint name="j" type="fixed"><parent link="01"/><child link="2"/></joint></robot>'
    assert compare_urdf(u_good, u_good)[0]
    assert not compare_urdf(u_good, u_bad)[0]


def test_cua_inspect_geometry_projection_catches_displaced_hole_and_ignores_label() -> None:
    import importlib.util

    spec = importlib.util.spec_from_file_location("cua_inspect_mod", TASK_ROOT / "tests/cua/inspect.py")
    assert spec is not None and spec.loader is not None
    cua_inspect_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cua_inspect_mod)

    ev_ref = {
        "body_count": 1,
        "total": {"volume_mm3": 58821.903, "area_mm2": 12214.159},
        "bodies": [{
            "name": "exported",
            "closed": True,
            "volume_mm3": 58821.903,
            "area_mm2": 12214.159,
            "faces": 7,
            "edges": 14,
            "vertices": 8,
            "bbox": {"min": [0.0, 0.0, 0.0], "max": [80.0, 50.0, 15.0]},
            "center_of_mass": [40.400564, 25.0, 7.5],
        }],
    }
    ev_renamed = json.loads(json.dumps(ev_ref))
    ev_renamed["bodies"][0]["name"] = "Plate"
    ev_shifted = json.loads(json.dumps(ev_ref))
    # 1 mm hole displacement shifts COM X from 40.400564 to 40.380536
    ev_shifted["bodies"][0]["center_of_mass"] = [40.380536, 25.0, 7.5]

    assert cua_inspect_mod._geom_close(cua_inspect_mod._geometry_projection(ev_ref), cua_inspect_mod._geometry_projection(ev_renamed))
    assert not cua_inspect_mod._geom_close(cua_inspect_mod._geometry_projection(ev_ref), cua_inspect_mod._geometry_projection(ev_shifted))

    # 0.2 mm hole shift (COM X 40.400564 -> 40.396558, delta 0.004006 mm) MUST be rejected!
    ev_shifted_02 = json.loads(json.dumps(ev_ref))
    ev_shifted_02["bodies"][0]["center_of_mass"] = [40.396558, 25.0, 7.5]
    assert not cua_inspect_mod._geom_close(cua_inspect_mod._geometry_projection(ev_ref), cua_inspect_mod._geometry_projection(ev_shifted_02))

    # Open surface alongside valid solid (volume_mm3=None) MUST NOT crash _geometry_projection
    ev_mixed = json.loads(json.dumps(ev_ref))
    ev_mixed["body_count"] = 2
    ev_mixed["bodies"].append({
        "name": "Patch1",
        "closed": False,
        "volume_mm3": None,
        "area_mm2": 400.0,
        "faces": 1,
        "edges": 4,
        "vertices": 4,
        "bbox": {"min": [0.0, 0.0, 0.0], "max": [20.0, 20.0, 0.0]},
        "center_of_mass": None,
    })
    proj_mixed = cua_inspect_mod._geometry_projection(ev_mixed)
    assert proj_mixed["body_count"] == 2
    assert cua_inspect_mod._has_positive_solid(proj_mixed)


def test_dxf_round2_audit_and_review_probes() -> None:
    # 1) AUD-014: Greedy matching must not reject byte-identical close parallel LINEs
    lines_dxf = (
        "0\nSECTION\n2\nENTITIES\n"
        "0\nLINE\n8\n0\n10\n200.10\n20\n0.0\n11\n200.10\n21\n50.0\n"
        "0\nLINE\n8\n0\n10\n199.95\n20\n0.0\n11\n199.95\n21\n50.0\n"
        "0\nLINE\n8\n0\n10\n199.80\n20\n0.0\n11\n199.80\n21\n50.0\n"
        "0\nENDSEC\n0\nEOF\n"
    )
    assert compare_dxf(lines_dxf, lines_dxf)[0]
    # Perturbed version requiring bipartite augmenting path (first-neighbor greedy fails)
    lines_pert = (
        "0\nSECTION\n2\nENTITIES\n"
        "0\nLINE\n8\n0\n10\n199.955\n20\n0.0\n11\n199.955\n21\n50.0\n"
        "0\nLINE\n8\n0\n10\n200.105\n20\n0.0\n11\n200.105\n21\n50.0\n"
        "0\nLINE\n8\n0\n10\n199.805\n20\n0.0\n11\n199.805\n21\n50.0\n"
        "0\nENDSEC\n0\nEOF\n"
    )
    assert compare_dxf(lines_dxf, lines_pert)[0]

    # 2) AUD-018: Nearly vertical LINE crossing x=0 within tolerance
    v0 = "0\nSECTION\n2\nENTITIES\n0\nLINE\n8\n0\n10\n0.0\n20\n0.0\n11\n0.0\n21\n100.0\n0\nENDSEC\n0\nEOF\n"
    vm = "0\nSECTION\n2\nENTITIES\n0\nLINE\n8\n0\n10\n0.0\n20\n0.0\n11\n-0.001\n21\n100.0\n0\nENDSEC\n0\nEOF\n"
    assert compare_dxf(v0, vm)[0]

    # 3) Group-999 ASCII DXF comment outside SECTION must be accepted
    assert compare_dxf(v0, "999\nCreated by CAD\n" + v0)[0]

    # 4) Invalid numeric HEADER value ($EXTMAX 10 oops) and missing LINE start XY must be rejected
    hdr_ok = "0\nSECTION\n2\nHEADER\n9\n$EXTMAX\n10\n90.0\n20\n50.0\n0\nENDSEC\n" + v0
    hdr_bad = hdr_ok.replace("90.0", "oops")
    assert compare_dxf(hdr_ok, hdr_ok)[0]
    assert not compare_dxf(hdr_ok, hdr_bad)[0]
    missing_start = "0\nSECTION\n2\nENTITIES\n0\nLINE\n8\n0\n11\n0.0\n21\n100.0\n0\nENDSEC\n0\nEOF\n"
    assert not compare_dxf(v0, missing_start)[0]

    # 5) Group-39 extrusion thickness (20.0 mm vs 0.0 mm) must be rejected
    thick = v0.replace("0\nLINE\n8\n0\n", "0\nLINE\n8\n0\n39\n20.0\n")
    assert not compare_dxf(v0, thick)[0]

    # 6) 2-vertex straight zero-bulge open LWPOLYLINE reversal matches; invalid group 90 rejected
    poly_a = (
        "0\nSECTION\n2\nENTITIES\n0\nLWPOLYLINE\n8\n0\n90\n2\n70\n0\n"
        "10\n80.0\n20\n135.0\n42\n0.0\n10\n80.0\n20\n165.0\n42\n0.0\n0\nENDSEC\n0\nEOF\n"
    )
    poly_rev = (
        "0\nSECTION\n2\nENTITIES\n0\nLWPOLYLINE\n8\n0\n90\n2\n70\n0\n"
        "10\n80.0\n20\n165.0\n42\n0.0\n10\n80.0\n20\n135.0\n42\n0.0\n0\nENDSEC\n0\nEOF\n"
    )
    poly_bad90 = poly_a.replace("90\n2\n", "90\ninvalid\n")
    poly_wrong90 = poly_a.replace("90\n2\n", "90\n3\n")
    assert compare_dxf(poly_a, poly_rev)[0]
    assert not compare_dxf(poly_a, poly_bad90)[0]
    assert not compare_dxf(poly_a, poly_wrong90)[0]


def test_json_key_order_multiview_tied_stats_cross_msg_ids_and_dxf_bytes(tmp_path: Path) -> None:
    # 1) AUD-015: Key insertion order must not change generated ID assignments
    row = {"view": "aaaaaaaaaaaaa", "sheet": "bbbbbbbbbbbbb", "stats": {"lines": 4}}
    assert compare_json(json.dumps([row]), json.dumps([row], sort_keys=True))

    # 2) AUD-015 Probe #13: Reversed standalone view-stats rows must match
    r1 = {"view": "aaaaaaaaaaaaa", "stats": {"lines": 4}}
    r2 = {"view": "bbbbbbbbbbbbb", "stats": {"lines": 8}}
    assert compare_json(json.dumps([r1, r2]), json.dumps([r2, r1]))

    # 3) coverage/F7: Multi-view drawing export with tied stats in random HashMap order matches when views pre-registered
    doc_a = [
        {"id": "1111111111111"},
        {"id": "2222222222222"},
        {"views": [{"view": "2222222222222", "stats": {"lines": 4}}, {"view": "1111111111111", "stats": {"lines": 4}}]},
    ]
    doc_b = [
        {"id": "aaaaaaaaaaaaa"},
        {"id": "bbbbbbbbbbbbb"},
        {"views": [{"view": "aaaaaaaaaaaaa", "stats": {"lines": 4}}, {"view": "bbbbbbbbbbbbb", "stats": {"lines": 4}}]},
    ]
    assert compare_json(json.dumps(doc_a), json.dumps(doc_b))

    # 4) AUD-011: Cross-message generated-ID integrity in NDJSON stream
    nd_ref = '{"jsonrpc":"2.0","id":1,"result":{"id":"aaaaaaaaaaaaa"}}\n{"jsonrpc":"2.0","id":2,"result":{"parent":"aaaaaaaaaaaaa"}}\n'
    nd_ok = '{"jsonrpc":"2.0","id":1,"result":{"id":"ccccccccccccc"}}\n{"jsonrpc":"2.0","id":2,"result":{"parent":"ccccccccccccc"}}\n'
    nd_bad = '{"jsonrpc":"2.0","id":1,"result":{"id":"ccccccccccccc"}}\n{"jsonrpc":"2.0","id":2,"result":{"parent":"ddddddddddddd"}}\n'
    assert compare_json_lines(nd_ref, nd_ok) == (True, True)
    assert compare_json_lines(nd_ref, nd_bad) == (True, False)

    # 5) AUD-016 + truthful staged-file byte validation
    rep_a = json.dumps({"path": "sheet.dxf", "bytes": 98})
    rep_b = json.dumps({"path": "sheet.dxf", "bytes": 70})
    assert compare_json(rep_a, rep_b)

    dxf_f = tmp_path / "sheet.dxf"
    dxf_f.write_bytes(b"x" * 70)
    rep_truth = tmp_path / "truth.json"
    rep_truth.write_text(rep_b, encoding="utf-8")
    rep_lie = tmp_path / "lie.json"
    rep_lie.write_text(rep_a, encoding="utf-8")
    assert _verify_export_byte_reports({"sheet.dxf": dxf_f, "truth.json": rep_truth})[0]
    assert not _verify_export_byte_reports({"sheet.dxf": dxf_f, "lie.json": rep_lie})[0]


def test_svg_compact_arc_flags() -> None:
    s1 = '<svg xmlns="http://www.w3.org/2000/svg"><path d="M 0 0 A 10 10 0 0 1 20 20"/></svg>'
    s2 = '<svg xmlns="http://www.w3.org/2000/svg"><path d="M0,0A10,10 0 0120,20"/></svg>'
    assert compare_svg(s1, s2)[0]


def test_dxf_round3_gap_lineweight_space_linetype_and_normal() -> None:
    rect = (
        "0\nSECTION\n2\nTABLES\n0\nTABLE\n2\nLAYER\n5\n2\n100\nAcDbSymbolTable\n"
        "0\nLAYER\n2\nOUTLINE\n70\n0\n62\n7\n6\nContinuous\n370\n50\n"
        "0\nENDTAB\n0\nENDSEC\n"
        "0\nSECTION\n2\nENTITIES\n"
        "0\nLINE\n8\nOUTLINE\n10\n0.0\n20\n0.0\n11\n90.0\n21\n0.0\n"
        "0\nLINE\n8\nOUTLINE\n10\n90.0\n20\n0.0\n11\n90.0\n21\n50.0\n"
        "0\nLINE\n8\nOUTLINE\n10\n90.0\n20\n50.0\n11\n0.0\n21\n50.0\n"
        "0\nLINE\n8\nOUTLINE\n10\n0.0\n20\n50.0\n11\n0.0\n21\n0.0\n"
        "0\nENDSEC\n0\nEOF\n"
    )
    assert compare_dxf(rect, rect)[0]
    # 1) 0.08 mm open gap at x=90 must be rejected (both tight tol and connectivity check)
    assert not compare_dxf(rect, rect.replace("11\n90.0\n21\n0.0", "11\n89.92\n21\n0.0", 1))[0]
    # 2) Nonnumeric lineweight (group 370) rejected; legal -3 accepted when matched
    assert not compare_dxf(rect, rect.replace("370\n50", "370\ninvalid"))[0]
    rect_neg_lw = rect.replace("370\n50", "370\n-3")
    assert compare_dxf(rect_neg_lw, rect_neg_lw)[0]
    # 3) Moving entities to paper space (group 67=1) must fail against model space (default 0)
    assert not compare_dxf(rect, rect.replace("8\nOUTLINE\n10\n0.0", "67\n1\n8\nOUTLINE\n10\n0.0"))[0]
    # 4) Changing layer linetype Continuous -> DASHED must fail
    assert not compare_dxf(rect, rect.replace("6\nContinuous", "6\nDASHED"))[0]
    # 5) Explicit +Z extrusion matches implicit +Z, while flipped -Z fails
    explicit_pos_z = rect.replace("21\n0.0\n", "21\n0.0\n210\n0.0\n220\n0.0\n230\n1.0\n", 1)
    flipped_neg_z = rect.replace("21\n0.0\n", "21\n0.0\n210\n0.0\n220\n0.0\n230\n-1.0\n", 1)
    assert compare_dxf(rect, explicit_pos_z)[0]
    assert not compare_dxf(rect, flipped_neg_z)[0]


def test_urdf_sidecar_verification_and_cua_hole_position_comparator(tmp_path: Path) -> None:
    import importlib.util

    urdf = tmp_path / "bot.urdf"
    urdf.write_text('<robot name="r"><link name="b"><visual><geometry><mesh filename="bot-base.stl"/></geometry></visual></link></robot>', encoding="utf-8")
    stl = tmp_path / "bot-base.stl"
    stl.write_bytes(b"solid b\nendsolid b\n")
    assert _verify_urdf_mesh_sidecars({"bot.urdf": urdf, "bot-base.stl": stl})[0]
    assert not _verify_urdf_mesh_sidecars({"bot.urdf": urdf})[0]

    spec = importlib.util.spec_from_file_location("cua_inspect_mod2", TASK_ROOT / "tests/cua/inspect.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    h_ref = mod._holes_projection([{"diameter": 10.0, "depth": 15.0, "through": True, "center": [20.0, 25.0, 15.0], "axis": [0.0, 0.0, -1.0]}])
    h_same = mod._holes_projection([{"diameter": 10.0, "depth": 15.0, "through": True, "center": [20.001, 25.0, 15.0], "axis": [0.0, 0.0, 1.0]}])
    h_shift05 = mod._holes_projection([{"diameter": 10.0, "depth": 15.0, "through": True, "center": [20.05, 25.0, 15.0], "axis": [0.0, 0.0, -1.0]}])
    assert mod._geom_close(h_ref, h_same)
    assert not mod._geom_close(h_ref, h_shift05)


def test_round4_audit_and_dxf_hardening(tmp_path: Path) -> None:
    # 1) AUD-024: Corrupted PDF header must fail validation before rasterization
    bad_pdf = tmp_path / "bad.pdf"
    bad_pdf.write_bytes(b"XXXXXXXX\n1 0 obj\n<<>>\nendobj\n%%EOF\n")
    good_pdf = tmp_path / "good.pdf"
    good_pdf.write_bytes(b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n")
    assert _validate_pdf_container(good_pdf)[0]
    assert not _validate_pdf_container(bad_pdf)[0]

    # 2) AUD-023: Single-message JSON-RPC stdout must enforce exact request ID equality
    r_rpc = tmp_path / "ref_stdout.txt"
    s_rpc_diff_int = tmp_path / "sub_stdout1.txt"
    s_rpc_float = tmp_path / "sub_stdout2.txt"
    s_rpc_str1 = tmp_path / "sub_stdout3.txt"
    s_rpc_str2 = tmp_path / "sub_stdout4.txt"
    r_rpc.write_text('{"jsonrpc":"2.0","id":10000,"result":{"ok":true}}\n', encoding="utf-8")
    s_rpc_diff_int.write_text('{"jsonrpc":"2.0","id":10001,"result":{"ok":true}}\n', encoding="utf-8")
    s_rpc_float.write_text('{"jsonrpc":"2.0","id":10000.0001,"result":{"ok":true}}\n', encoding="utf-8")
    s_rpc_str1.write_text('{"jsonrpc":"2.0","id":"aaaaaaaaaaaaa","result":{"ok":true}}\n', encoding="utf-8")
    s_rpc_str2.write_text('{"jsonrpc":"2.0","id":"bbbbbbbbbbbbb","result":{"ok":true}}\n', encoding="utf-8")
    assert not compare_output_file("stdout.txt", r_rpc, s_rpc_diff_int, Path("cli"))[0]
    assert not compare_output_file("stdout.txt", r_rpc, s_rpc_float, Path("cli"))[0]
    assert not compare_output_file("stdout.txt", s_rpc_str1, s_rpc_str2, Path("cli"))[0]

    # 3) sheet-dxf-defaults + AUD-020: ByLayer 62=256 / 370=-1 & reordered CIRCLE fields match
    circ_a = "0\nSECTION\n2\nENTITIES\n0\nCIRCLE\n5\n43\n8\nOUTLINE\n10\n20.0\n20\n20.0\n40\n5.0\n0\nENDSEC\n0\nEOF\n"
    circ_b = "0\nSECTION\n2\nENTITIES\n0\nCIRCLE\n5\nFF\n8\nOUTLINE\n62\n256\n370\n-1\n39\n0.0\n10\n20.0\n20\n20.0\n40\n5.0\n0\nENDSEC\n0\nEOF\n"
    assert compare_dxf(circ_a, circ_b)[0]
    # Non-ByLayer color override must fail
    assert not compare_dxf(circ_a, circ_b.replace("62\n256", "62\n1"))[0]

    # 4) sheet-dxf-syntax + truecolor 420: underscores, non-hex handle, invalid 420 rejected
    assert not compare_dxf(circ_a, circ_a.replace("20.0", "2_0.0", 1))[0]
    assert not compare_dxf(circ_a, circ_a.replace("5\n43", "5\nnot_hex"))[0]
    assert not compare_dxf(circ_a, circ_a.replace("8\nOUTLINE", "420\ninvalid\n8\nOUTLINE"))[0]

    # 5) drawing-dxf-bulge + AUD-022: 0.009 bulge on 600 mm chord (2.7 mm bow) rejected
    lw_straight = (
        "0\nSECTION\n2\nENTITIES\n0\nLWPOLYLINE\n8\n0\n90\n2\n70\n0\n"
        "10\n0.0\n20\n0.0\n42\n0.0\n10\n600.0\n20\n0.0\n42\n0.0\n0\nENDSEC\n0\nEOF\n"
    )
    lw_bowed = lw_straight.replace("42\n0.0\n10\n600.0", "42\n0.009\n10\n600.0")
    assert compare_dxf(lw_straight, lw_straight)[0]
    assert not compare_dxf(lw_straight, lw_bowed)[0]

    # 6) drawing-dxf-plot: LAYER 290=1 equals omitted, 290=0 fails
    lay = "0\nSECTION\n2\nTABLES\n0\nTABLE\n2\nLAYER\n0\nLAYER\n2\nVISIBLE\n70\n0\n62\n7\n0\nENDTAB\n0\nENDSEC\n" + circ_a
    assert compare_dxf(lay, lay.replace("62\n7\n", "62\n7\n290\n1\n"))[0]
    assert not compare_dxf(lay, lay.replace("62\n7\n", "62\n7\n290\n0\n"))[0]

    # 7) drawing-dxf-spline: non-monotonic knot vector rejected
    sp_ok = (
        "0\nSECTION\n2\nENTITIES\n0\nSPLINE\n8\n0\n71\n3\n72\n8\n73\n4\n"
        "40\n0.0\n40\n0.0\n40\n0.0\n40\n0.0\n40\n1.0\n40\n1.0\n40\n1.0\n40\n1.0\n"
        "10\n0\n20\n0\n10\n10\n20\n5\n10\n20\n20\n5\n10\n30\n20\n0\n0\nENDSEC\n0\nEOF\n"
    )
    sp_bad = sp_ok.replace("40\n1.0\n40\n1.0\n40\n1.0\n40\n1.0", "40\n0.999\n40\n1.0\n40\n0.999\n40\n1.0")
    assert compare_dxf(sp_ok, sp_ok)[0]
    assert not compare_dxf(sp_ok, sp_bad)[0]


def test_round5_audit_dxf_svg_gltf_json_and_step_hardening(tmp_path: Path) -> None:
    # 1) 06/duplicate-fields, unicode digits, plot-style handle 390, and layer case
    base = (
        "0\nSECTION\n2\nTABLES\n0\nTABLE\n2\nLTYPE\n"
        "0\nLTYPE\n5\n10\n2\nDASHED\n73\n2\n40\n19.05\n49\n12.7\n49\n-6.35\n"
        "0\nENDTAB\n0\nTABLE\n2\nLAYER\n"
        "0\nLAYER\n5\n20\n2\nOUTLINE\n70\n0\n62\n7\n6\nDASHED\n390\n27\n"
        "0\nENDTAB\n0\nENDSEC\n"
        "0\nSECTION\n2\nENTITIES\n"
        "0\nLINE\n5\n42\n8\nOUTLINE\n10\n0.0\n20\n0.0\n11\n90.0\n21\n0.0\n"
        "0\nLINE\n5\n43\n8\nOUTLINE\n10\n90.0\n20\n0.0\n11\n90.0\n21\n50.0\n"
        "0\nENDSEC\n0\nSECTION\n2\nOBJECTS\n0\nACDBPLACEHOLDER\n5\n27\n0\nENDSEC\n0\nEOF\n"
    )
    assert compare_dxf(base, base)[0]
    # Layer case-insensitive reference matches
    assert compare_dxf(base, base.replace("8\nOUTLINE", "8\noutline"))[0]
    # Duplicate LINE X endpoint or duplicate object handle rejected
    assert not compare_dxf(base, base.replace("11\n90.0\n21\n0.0", "11\n45.0\n11\n90.0\n21\n0.0"))[0]
    assert not compare_dxf(base, base.replace("5\n43\n", "5\n42\n"))[0]
    # Fullwidth Unicode digits & invalid plot-style handle 390 rejected
    assert not compare_dxf(base, base.replace("11\n90.0", "11\n\uff19\uff10.0"))[0]
    assert not compare_dxf(base, base.replace("390\n27", "390\nwrong"))[0]
    # True-color override 420 on layer & changed LTYPE dash pattern rejected
    assert not compare_dxf(base, base.replace("62\n7\n", "62\n7\n420\n16711680\n"))[0]
    assert not compare_dxf(base, base.replace("40\n19.05\n49\n12.7\n49\n-6.35", "40\n2.0\n49\n1.0\n49\n-1.0"))[0]
    # Radius-scaled tilted normal (0.009 tilt at X=230 -> 2.07 mm displacement) rejected; scaled +Z accepted
    lw_230 = (
        "0\nSECTION\n2\nENTITIES\n0\nLWPOLYLINE\n8\n0\n90\n2\n70\n0\n"
        "10\n0.0\n20\n0.0\n42\n0.0\n10\n230.0\n20\n0.0\n42\n0.0\n0\nENDSEC\n0\nEOF\n"
    )
    assert compare_dxf(lw_230, lw_230.replace("0\nENDSEC", "210\n0.0\n220\n0.0\n230\n2.0\n0\nENDSEC"))[0]
    assert not compare_dxf(lw_230, lw_230.replace("0\nENDSEC", "210\n0.009\n220\n0.0\n230\n0.99995949918\n0\nENDSEC"))[0]

    # 2) AUD-029: Closed LWPOLYLINE cyclic rotation matches
    closed_a = (
        "0\nSECTION\n2\nENTITIES\n0\nLWPOLYLINE\n8\nCUT\n90\n4\n70\n1\n"
        "10\n0\n20\n0\n42\n0\n10\n200\n20\n0\n42\n0\n10\n200\n20\n100\n42\n0\n10\n0\n20\n100\n42\n0\n0\nENDSEC\n0\nEOF\n"
    )
    closed_rot = (
        "0\nSECTION\n2\nENTITIES\n0\nLWPOLYLINE\n8\nCUT\n90\n4\n70\n1\n"
        "10\n200\n20\n0\n42\n0\n10\n200\n20\n100\n42\n0\n10\n0\n20\n100\n42\n0\n10\n0\n20\n0\n42\n0\n0\nENDSEC\n0\nEOF\n"
    )
    assert compare_dxf(closed_a, closed_rot)[0]

    # 3) AUD-032: Near-full ARC (359.997 deg) vs tiny sliver (0.003 deg) rejected; zero-crossing matches
    arc_full = "0\nSECTION\n2\nENTITIES\n0\nARC\n8\n0\n10\n0\n20\n0\n40\n100\n50\n90\n51\n89.997\n0\nENDSEC\n0\nEOF\n"
    arc_sliver = "0\nSECTION\n2\nENTITIES\n0\nARC\n8\n0\n10\n0\n20\n0\n40\n100\n50\n90\n51\n90.003\n0\nENDSEC\n0\nEOF\n"
    assert not compare_dxf(arc_full, arc_sliver)[0]
    arc_z1 = "0\nSECTION\n2\nENTITIES\n0\nARC\n8\n0\n10\n0\n20\n0\n40\n100\n50\n359.999\n51\n10\n0\nENDSEC\n0\nEOF\n"
    arc_z2 = "0\nSECTION\n2\nENTITIES\n0\nARC\n8\n0\n10\n0\n20\n0\n40\n100\n50\n0.001\n51\n10\n0\nENDSEC\n0\nEOF\n"
    assert compare_dxf(arc_z1, arc_z2)[0]

    # 4) AUD-031 & AUD-034: Strict SVG path commas & S/T smooth Bezier expansion
    s_ref = '<svg xmlns="http://www.w3.org/2000/svg"><path d="M10 10 H210 V110 H10 Z"/></svg>'
    for bad_d in ("M10,,10 H210 V110 H10 Z", "M10,10,H210 V110 H10 Z", "M,10,10 H210 V110 H10 Z"):
        assert not compare_svg(s_ref, f'<svg xmlns="http://www.w3.org/2000/svg"><path d="{bad_d}"/></svg>')[0]
    assert compare_svg(
        '<svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0 C10 10 20 10 30 0 C40 -10 50 -10 60 0"/></svg>',
        '<svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0 C10 10 20 10 30 0 S50 -10 60 0"/></svg>',
    )[0]
    assert compare_svg(
        '<svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0 Q10 10 20 0 Q30 -10 40 0"/></svg>',
        '<svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0 Q10 10 20 0 T40 0"/></svg>',
    )[0]

    # 5) AUD-030: Structured .gltf ignores formatting/key order
    g = {"asset": {"version": "2.0"}, "buffers": [{"byteLength": 36, "uri": "data:application/octet-stream;base64,AAAA"}]}
    gr, gs = tmp_path / "r.gltf", tmp_path / "s.gltf"
    gr.write_text(json.dumps(g), encoding="utf-8")
    gs.write_text(json.dumps(g, indent=2, sort_keys=True), encoding="utf-8")
    assert compare_gltf(gr, gs)[0]
    assert compare_output_file("part.gltf", gr, gs, Path("cli"))[0]

    # 6) AUD-035: Structured CLI JSON stdout never falls back to regex text masking
    jr, js_bad = tmp_path / "jr.txt", tmp_path / "js_bad.txt"
    jr.write_text('{"elapsed_ms": 12, "volume": 15}\n', encoding="utf-8")
    js_bad.write_text('{"elapsed_ms": --, "volume": 15}\n', encoding="utf-8")
    assert not compare_output_file("stdout.txt", jr, js_bad, Path("cli"))[0]
    jr2, js2 = tmp_path / "jr2.txt", tmp_path / "js2.txt"
    jr2.write_text(json.dumps([{"id": "aaaaaaaaaaaaa"}, {"id": "bbbbbbbbbbbbb"}], indent=2), encoding="utf-8")
    js2.write_text(json.dumps([{"id": "ccccccccccccc"}, {"id": "ccccccccccccc"}], indent=2), encoding="utf-8")
    assert not compare_output_file("stdout.txt", jr2, js2, Path("cli"))[0]

    # 7) 09/step-invalid-schema & step-invalid-shell
    step_ok = (
        "ISO-10303-21;\nHEADER;\nFILE_DESCRIPTION(('t'),'2;1');\nFILE_NAME('a','t',(''),(''),'','','');\n"
        "FILE_SCHEMA(('AUTOMOTIVE_DESIGN'));\nENDSEC;\nDATA;\n"
        "#13=SURFACE();\n#11=ADVANCED_FACE('',(),#13,.T.);\n#10=CLOSED_SHELL('',(#11));\n#12=MANIFOLD_SOLID_BREP('Body',#10);\nENDSEC;\nEND-ISO-10303-21;\n"
    )
    sf_ok = tmp_path / "ok.step"
    sf_nosch = tmp_path / "nosch.step"
    sf_open = tmp_path / "open.step"
    sf_ok.write_text(step_ok, encoding="utf-8")
    sf_nosch.write_text(step_ok.replace("FILE_SCHEMA(('AUTOMOTIVE_DESIGN'));\n", ""), encoding="utf-8")
    sf_open.write_text(step_ok.replace("CLOSED_SHELL", "OPEN_SHELL"), encoding="utf-8")
    assert validate_step_file(sf_ok)[0]
    assert not validate_step_file(sf_nosch)[0]
    assert not validate_step_file(sf_open)[0]


def test_round6_audit_fixes(tmp_path: Path) -> None:
    # 1) AUD-029: Closed LWPOLYLINE rotation keeps segment widths attached to vertices
    lw_w1 = (
        "0\nSECTION\n2\nENTITIES\n0\nLWPOLYLINE\n8\nCUT\n90\n4\n70\n1\n"
        "10\n0\n20\n0\n40\n15\n41\n15\n10\n200\n20\n0\n40\n1\n41\n1\n"
        "10\n200\n20\n100\n40\n1\n41\n1\n10\n0\n20\n100\n40\n1\n41\n1\n0\nENDSEC\n0\nEOF\n"
    )
    lw_w_rot_ok = (
        "0\nSECTION\n2\nENTITIES\n0\nLWPOLYLINE\n8\nCUT\n90\n4\n70\n1\n"
        "10\n200\n20\n0\n40\n1\n41\n1\n10\n200\n20\n100\n40\n1\n41\n1\n"
        "10\n0\n20\n100\n40\n1\n41\n1\n10\n0\n20\n0\n40\n15\n41\n15\n0\nENDSEC\n0\nEOF\n"
    )
    lw_w_detached = (
        "0\nSECTION\n2\nENTITIES\n0\nLWPOLYLINE\n8\nCUT\n90\n4\n70\n1\n"
        "10\n200\n20\n0\n40\n15\n41\n15\n10\n200\n20\n100\n40\n1\n41\n1\n"
        "10\n0\n20\n100\n40\n1\n41\n1\n10\n0\n20\n0\n40\n1\n41\n1\n0\nENDSEC\n0\nEOF\n"
    )
    assert compare_dxf(lw_w1, lw_w_rot_ok)[0]
    assert not compare_dxf(lw_w1, lw_w_detached)[0]

    # 2) AUD-039: DXF BLOCKS + INSERT expansion rejects changed or empty block geometry
    blk = (
        "0\nSECTION\n2\nBLOCKS\n0\nBLOCK\n2\nPART\n10\n0\n20\n0\n30\n0\n"
        "0\nCIRCLE\n8\n0\n10\n0\n20\n0\n40\n100\n0\nENDBLK\n0\nENDSEC\n"
        "0\nSECTION\n2\nENTITIES\n0\nINSERT\n8\n0\n2\nPART\n10\n50\n20\n50\n0\nENDSEC\n0\nEOF\n"
    )
    assert compare_dxf(blk, blk)[0]
    assert not compare_dxf(blk, blk.replace("40\n100", "40\n1"))[0]
    assert not compare_dxf(blk, blk.replace("0\nCIRCLE\n8\n0\n10\n0\n20\n0\n40\n100\n", ""))[0]

    # 3) AUD-040, AUD-041, AUD-042: SVG ID mapping + dangling ref, scalar length comma, near-full vs vanished arc
    svg_use_a = '<svg xmlns="http://www.w3.org/2000/svg"><defs><rect id="a123456789012" width="10" height="10"/></defs><use href="#a123456789012"/></svg>'
    svg_use_b = '<svg xmlns="http://www.w3.org/2000/svg"><defs><rect id="b123456789012" width="10" height="10"/></defs><use href="#b123456789012"/></svg>'
    svg_use_dangling = '<svg xmlns="http://www.w3.org/2000/svg"><defs><rect id="a123456789012" width="10" height="10"/></defs><use href="#b123456789012"/></svg>'
    assert compare_svg(svg_use_a, svg_use_b)[0]
    assert not compare_svg(svg_use_a, svg_use_dangling)[0]
    svg_rect = '<svg xmlns="http://www.w3.org/2000/svg"><rect width="100" height="100"/></svg>'
    assert not compare_svg(svg_rect, svg_rect.replace('width="100"', 'width="100,"'))[0]
    assert not compare_svg(svg_rect, svg_rect.replace('width="100"', 'width=",100"'))[0]
    assert not compare_svg(
        '<svg xmlns="http://www.w3.org/2000/svg"><path d="M150 100 A50 50 0 1 1 149.99 100"/></svg>',
        '<svg xmlns="http://www.w3.org/2000/svg"><path d="M150 100 A50 50 0 1 1 150 100"/></svg>',
    )[0]

    # 4) AUD-043: Volatile keys never erased from schemas or runtime objects
    sch_a = json.dumps({"type": "object", "properties": {"duration_ms": {"type": "number"}, "port": {"type": "integer"}, "token": {"type": "string"}}})
    sch_empty = json.dumps({"type": "object", "properties": {}})
    assert not compare_json(sch_a, sch_empty)
    assert not compare_json('{"port": 3210, "token": "abcd"}', "{}")
    assert compare_json('{"port": 3210, "token": "abcd"}', '{"port": 9999, "token": "wxyz"}')

    # 5) AUD-044: Multi-record CLI JSON stdout never falls back to compare_text on syntax error
    mr = tmp_path / "mref.txt"
    ms = tmp_path / "msub.txt"
    mr.write_text('{"elapsed_ms": 12, "v": 1}\n{"elapsed_ms": 20, "v": 2}\n', encoding="utf-8")
    ms.write_text('{"elapsed_ms": --, "v": 1}\n{"elapsed_ms": 20, "v": 2}\n', encoding="utf-8")
    assert not compare_output_file("stdout.txt", mr, ms, Path("cli"))[0]


def test_round7_hardening_fixes(tmp_path: Path) -> None:
    import struct
    import zipfile

    # 1) STEP header argument validation + quoted ENDSEC; inside FILE_NAME
    step_ok = (
        "ISO-10303-21;\nHEADER;\n"
        "FILE_DESCRIPTION(('SolidCraft model'),'2;1');\n"
        "FILE_NAME('exported.step','',(''),(''),'SolidCraft','SolidCraft','');\n"
        "FILE_SCHEMA(('AP242_MANAGED_MODEL_BASED_3D_ENGINEERING_MIM_LF'));\n"
        "ENDSEC;\nDATA;\n"
        "#1=CLOSED_SHELL('',());\n"
        "#2=MANIFOLD_SOLID_BREP('Body1',#1);\n"
        "ENDSEC;\nEND-ISO-10303-21;\n"
    )
    sf_quoted = tmp_path / "quoted.step"
    sf_quoted.write_text(step_ok.replace("'exported.step'", "'ENDSEC; example.step'"), encoding="utf-8")
    assert validate_step_file(sf_quoted)[0]

    for bad_name, bad_text in [
        ("empty_fn.step", step_ok.replace("FILE_NAME('exported.step','',(''),(''),'SolidCraft','SolidCraft','');", "FILE_NAME();")),
        ("empty_fd.step", step_ok.replace("FILE_DESCRIPTION(('SolidCraft model'),'2;1');", "FILE_DESCRIPTION();")),
        ("blank_schema.step", step_ok.replace("'AP242_MANAGED_MODEL_BASED_3D_ENGINEERING_MIM_LF'", "''")),
    ]:
        p = tmp_path / bad_name
        p.write_text(bad_text, encoding="utf-8")
        assert not validate_step_file(p)[0], bad_name

    # 2) DXF conflicting $INSUNITS, LTYPE dash count (group 73), and effective linetype scale (group 48 / $LTSCALE)
    dxf_units_ok = (
        "0\nSECTION\n2\nHEADER\n9\n$INSUNITS\n70\n4\n0\nENDSEC\n"
        "0\nSECTION\n2\nENTITIES\n0\nLINE\n8\n0\n10\n0\n20\n0\n11\n10\n21\n0\n0\nENDSEC\n0\nEOF\n"
    )
    dxf_units_conflict = dxf_units_ok.replace("70\n4\n", "70\n1\n70\n4\n", 1)
    assert compare_dxf(dxf_units_ok, dxf_units_ok)[0]
    assert not compare_dxf(dxf_units_ok, dxf_units_conflict)[0]

    dxf_dashed = (
        "0\nSECTION\n2\nTABLES\n0\nTABLE\n2\nLTYPE\n"
        "0\nLTYPE\n2\nDASHED\n70\n0\n3\nDashed\n72\n65\n73\n2\n40\n19.05\n49\n12.7\n49\n-6.35\n"
        "0\nENDTAB\n0\nTABLE\n2\nLAYER\n0\nLAYER\n2\nDASHED\n70\n0\n62\n7\n6\nDASHED\n0\nENDTAB\n0\nENDSEC\n"
        "0\nSECTION\n2\nENTITIES\n0\nLINE\n8\nDASHED\n10\n0\n20\n0\n11\n100\n21\n0\n0\nENDSEC\n0\nEOF\n"
    )
    assert compare_dxf(dxf_dashed, dxf_dashed)[0]
    assert not compare_dxf(dxf_dashed, dxf_dashed.replace("73\n2\n", "73\n5\n", 1))[0]
    assert compare_dxf(dxf_dashed, dxf_dashed.replace("8\nDASHED\n", "8\nDASHED\n48\n1.0\n"))[0]
    assert not compare_dxf(dxf_dashed, dxf_dashed.replace("8\nDASHED\n", "8\nDASHED\n48\n0.1\n"))[0]
    assert not compare_dxf(dxf_dashed, "0\nSECTION\n2\nHEADER\n9\n$LTSCALE\n40\n2.0\n0\nENDSEC\n" + dxf_dashed)[0]

    # 3) DXF INSERT non-uniform scale & MINSERT grid + classic POLYLINE vertex order + extreme float safety
    def _dxf_ins(y: float = 1.0, n: int = 1) -> str:
        return (
            "0\nSECTION\n2\nBLOCKS\n0\nBLOCK\n2\nPART\n10\n0\n20\n0\n"
            "0\nCIRCLE\n10\n0\n20\n0\n40\n100\n0\nENDBLK\n0\nENDSEC\n"
            f"0\nSECTION\n2\nENTITIES\n0\nINSERT\n2\nPART\n10\n0\n20\n0\n41\n1\n42\n{y}\n70\n{n}\n44\n300\n0\nENDSEC\n0\nEOF\n"
        )

    assert not compare_dxf(_dxf_ins(3.0, 1), _dxf_ins(1.0, 1))[0]
    assert not compare_dxf(_dxf_ins(1.0, 10), _dxf_ins(1.0, 1))[0]

    def _classic_poly(pts: list[tuple[int, int]]) -> str:
        body = "".join(f"0\nVERTEX\n8\nCUT\n10\n{x}\n20\n{y}\n30\n0\n" for x, y in pts)
        return f"0\nSECTION\n2\nENTITIES\n0\nPOLYLINE\n8\nCUT\n66\n1\n10\n0\n20\n0\n30\n0\n70\n1\n{body}0\nSEQEND\n8\nCUT\n0\nENDSEC\n0\nEOF\n"

    a, b, c, e = (0, 0), (200, 0), (200, 100), (0, 100)
    assert compare_dxf(_classic_poly([a, b, c, e]), _classic_poly([b, c, e, a]))[0]
    assert not compare_dxf(_classic_poly([a, b, c, e]), _classic_poly([a, c, b, e]))[0]

    dxf_huge = "0\nSECTION\n2\nENTITIES\n0\nLINE\n10\n1e308\n20\n0\n11\n1\n21\n1\n0\nENDSEC\n0\nEOF\n"
    dxf_zero = dxf_huge.replace("1e308", "0")
    assert not compare_dxf(dxf_zero, dxf_huge)[0]

    # 4) SVG near-360° arc flip, <text> length lists + font-size keywords, <style> #id selector, deep SVG/JSON
    def arc_p(x: float) -> str:
        return f'<svg xmlns="http://www.w3.org/2000/svg" width="300" height="300"><path fill="none" stroke="black" d="M150 150 A60 60 0 1 1 {x} 150"/></svg>'

    assert not compare_svg(arc_p(149.99), arc_p(150.01))[0]
    assert compare_svg(
        '<svg xmlns="http://www.w3.org/2000/svg"><text x="10 30 50" y="20" font-size="medium">ABC</text></svg>',
        '<svg xmlns="http://www.w3.org/2000/svg"><text x="10 30 50" y="20" font-size="medium">ABC</text></svg>',
    )[0]

    def sty(name: str) -> str:
        return f'<svg xmlns="http://www.w3.org/2000/svg"><style>#view {{display:none}}</style><rect id="{name}" width="200" height="200"/></svg>'
    assert not compare_svg(sty("part"), sty("view"))[0]
    assert compare_svg(sty("view"), sty("v2").replace("#view", "#v2"))[0]

    r_deep, s_deep = tmp_path / "r.json", tmp_path / "s.json"
    r_deep.write_text("[]", encoding="utf-8")
    s_deep.write_text("[" * 1200 + "]" * 1200, encoding="utf-8")
    assert not compare_output_file("x.json", r_deep, s_deep, Path("cli"))[0]
    r_sdeep, s_sdeep = tmp_path / "r.svg", tmp_path / "s.svg"
    r_sdeep.write_text('<svg xmlns="http://www.w3.org/2000/svg"/>', encoding="utf-8")
    s_sdeep.write_text('<svg xmlns="http://www.w3.org/2000/svg">' + "<g>" * 1100 + "</g>" * 1100 + "</svg>", encoding="utf-8")
    assert not compare_output_file("x.svg", r_sdeep, s_sdeep, Path("cli"))[0]

    # 5) USDZ invalid UTF-8 filename + glTF malformed buffers & buffer content parity
    rz, sz = tmp_path / "r.usdz", tmp_path / "s.usdz"
    with zipfile.ZipFile(rz, "w") as zf:
        zf.writestr("é.usda", "test")
    sz.write_bytes(rz.read_bytes().replace("é".encode("utf-8"), b"\xff\xff"))
    assert not compare_output_file("x.usdz", rz, sz, Path("cli"))[0]

    gd_r, gd_s = tmp_path / "gr", tmp_path / "gs"
    gd_r.mkdir()
    gd_s.mkdir()
    (gd_r / "b.bin").write_bytes(struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0))
    (gd_s / "b.bin").write_bytes(bytes(36))
    gltf_txt = '{"asset":{"version":"2.0"},"buffers":[{"uri":"b.bin","byteLength":36}]}'
    (gd_r / "a.gltf").write_text(gltf_txt, encoding="utf-8")
    (gd_s / "a.gltf").write_text(gltf_txt, encoding="utf-8")
    assert not compare_output_file("a.gltf", gd_r / "a.gltf", gd_s / "a.gltf", Path("cli"))[0]
    (gd_s / "a.gltf").write_text('{"asset":{"version":"2.0"},"buffers":1}', encoding="utf-8")
    assert not compare_output_file("a.gltf", gd_r / "a.gltf", gd_s / "a.gltf", Path("cli"))[0]

    # 6) Volatile scalar sentinels & symmetric pretty/compact JSON stdout
    assert not compare_json('{"port": 3210, "token": "abcd"}', '{"port": -1, "token": "abcd"}')
    assert not compare_json('{"elapsed_ms": 10}', '{"elapsed_ms": "<VOLATILE_NUM>"}')
    assert not compare_json('{"params": {"duration_ms": 500}}', '{"params": {"duration_ms": 0}}')
    r_j, s_j = tmp_path / "r_out.txt", tmp_path / "s_out.txt"
    r_j.write_text('{"x": 1}', encoding="utf-8")
    s_j.write_text('{\n  "x": 1\n}', encoding="utf-8")
    assert compare_output_file("stdout.txt", r_j, s_j, Path("cli"))[0]
    assert compare_output_file("stdout.txt", s_j, r_j, Path("cli"))[0]


def test_round8_dxf_svg_and_json_hardening(tmp_path: Path) -> None:
    # 1) DXF unclosed TABLE/ENDTAB & BLOCK/ENDBLK records (06/dxf-unclosed-records)
    tbl_ok = (
        "0\nSECTION\n2\nTABLES\n0\nTABLE\n2\nLAYER\n0\nLAYER\n2\n0\n70\n0\n62\n7\n6\nCONTINUOUS\n0\nENDTAB\n0\nENDSEC\n"
        "0\nSECTION\n2\nBLOCKS\n0\nBLOCK\n2\nB1\n10\n0\n20\n0\n30\n0\n0\nENDBLK\n0\nENDSEC\n"
        "0\nSECTION\n2\nENTITIES\n0\nLINE\n8\n0\n10\n0\n20\n0\n11\n10\n21\n0\n0\nENDSEC\n0\nEOF\n"
    )
    assert compare_dxf(tbl_ok, tbl_ok)[0]
    assert not compare_dxf(tbl_ok, tbl_ok.replace("0\nENDTAB\n", ""))[0]
    assert not compare_dxf(tbl_ok, tbl_ok.replace("0\nENDBLK\n", ""))[0]

    # 2) DXF contradictory subclass marker (08/dxf-subclass-validation) & empty SPLINE knot vector (08/dxf-empty-knot-vector)
    lw_sc = (
        "0\nSECTION\n2\nENTITIES\n0\nLWPOLYLINE\n100\nAcDbEntity\n8\n0\n100\nAcDbPolyline\n90\n2\n70\n0\n"
        "10\n0\n20\n0\n10\n10\n20\n0\n0\nENDSEC\n0\nEOF\n"
    )
    assert compare_dxf(lw_sc, lw_sc)[0]
    assert not compare_dxf(lw_sc, lw_sc.replace("AcDbPolyline", "AcDbCircle"))[0]

    spl_ok = (
        "0\nSECTION\n2\nENTITIES\n0\nSPLINE\n100\nAcDbEntity\n8\n0\n100\nAcDbSpline\n"
        "70\n8\n71\n2\n72\n6\n73\n3\n74\n0\n"
        "40\n0\n40\n0\n40\n0\n40\n1\n40\n1\n40\n1\n"
        "10\n0\n20\n0\n10\n5\n20\n5\n10\n10\n20\n0\n0\nENDSEC\n0\nEOF\n"
    )
    spl_empty_knots = (
        "0\nSECTION\n2\nENTITIES\n0\nSPLINE\n100\nAcDbEntity\n8\n0\n100\nAcDbSpline\n"
        "70\n8\n71\n2\n72\n0\n73\n3\n74\n0\n"
        "10\n0\n20\n0\n10\n5\n20\n5\n10\n10\n20\n0\n0\nENDSEC\n0\nEOF\n"
    )
    assert compare_dxf(spl_ok, spl_ok)[0]
    assert not compare_dxf(spl_ok, spl_empty_knots)[0]
    assert not compare_dxf(spl_empty_knots, spl_empty_knots)[0]

    # 3) DXF INSERT TEXT/ARC mirror, 3D POLYLINE vertex Z, and DIMENSION group 14/24/34
    def _blk(body: str, x: float = 0.0, scale: float = 1.0) -> str:
        return (
            "0\nSECTION\n2\nBLOCKS\n0\nBLOCK\n2\nPART\n70\n0\n10\n0\n20\n0\n30\n0\n"
            + body
            + f"0\nENDBLK\n0\nENDSEC\n0\nSECTION\n2\nENTITIES\n0\nINSERT\n2\nPART\n10\n{x}\n20\n0\n41\n{scale}\n0\nENDSEC\n0\nEOF\n"
        )

    t_body = "0\nTEXT\n8\nLABEL\n10\n0\n20\n0\n40\n15\n1\nCUT HERE\n"
    a_body = "0\nARC\n8\nCUT\n10\n0\n20\n0\n40\n100\n50\n0\n51\n90\n"
    assert not compare_dxf(_blk(t_body), _blk(t_body, x=500))[0]
    assert not compare_dxf(_blk(t_body), _blk(t_body, scale=-1))[0]
    assert not compare_dxf(_blk(a_body), _blk(a_body, scale=-1))[0]

    def _poly3d(z: float) -> str:
        verts = "".join(f"0\nVERTEX\n8\nCUT\n10\n{x}\n20\n0\n30\n{v}\n70\n32\n" for x, v in [(0, 0), (100, z), (200, 0)])
        return f"0\nSECTION\n2\nENTITIES\n0\nPOLYLINE\n8\nCUT\n66\n1\n70\n8\n10\n0\n20\n0\n30\n0\n{verts}0\nSEQEND\n8\nCUT\n0\nENDSEC\n0\nEOF\n"

    assert not compare_dxf(_poly3d(100), _poly3d(0))[0]

    dim_a = "0\nSECTION\n2\nENTITIES\n0\nDIMENSION\n8\nDIMS\n10\n100\n20\n50\n30\n0\n11\n50\n21\n52\n31\n0\n70\n32\n1\n<>\n13\n0\n23\n0\n33\n0\n14\n100\n24\n0\n34\n0\n50\n0\n0\nENDSEC\n0\nEOF\n"
    assert not compare_dxf(dim_a, dim_a.replace("14\n100", "14\n200"))[0]

    # 4) SVG quoted url('#id'), tight scale/stroke/large-offset tolerances
    def _qsvg(ident: str, ref: str) -> str:
        return f'<svg xmlns="http://www.w3.org/2000/svg"><defs><clipPath id="{ident}"><rect width="10" height="10"/></clipPath></defs><rect width="100" height="100" clip-path="url(\'#{ref}\')"/></svg>'

    assert compare_svg(_qsvg("a", "a"), _qsvg("b", "b"))[0]
    assert not compare_svg(_qsvg("a", "a"), _qsvg("b", "a"))[0]
    assert not compare_svg(
        '<svg xmlns="http://www.w3.org/2000/svg"><g transform="scale(0.0005)"><rect width="1000000" height="1000000"/></g></svg>',
        '<svg xmlns="http://www.w3.org/2000/svg"><g transform="scale(0)"><rect width="1000000" height="1000000"/></g></svg>',
    )[0]
    assert not compare_svg(
        '<svg xmlns="http://www.w3.org/2000/svg"><rect x="100000" width="90" height="500"/></svg>',
        '<svg xmlns="http://www.w3.org/2000/svg"><rect x="99900" width="90" height="500"/></svg>',
    )[0]

    # 5) Deep byte-report JSON & huge volatile integer overflow safety + strip_volatile JSON serializability
    deep_f = tmp_path / "deep.json"
    deep_f.write_text("[" * 1200 + "]" * 1200, encoding="utf-8")
    _verify_export_byte_reports({"deep.json": deep_f})  # must not raise RecursionError
    assert not compare_json('{"elapsed_ms": 10}', json.dumps({"elapsed_ms": 10**350}))
    from verifier.compare import strip_volatile

    assert json.dumps(strip_volatile({"ms": 0.05, "port": 8080}), default=str)


def test_round9_dxf_step_svg_and_urdf_hardening(tmp_path: Path) -> None:
    # 1) DXF unnamed TABLE & wrong table record (06/unnamed-layer-table)
    tbl_ok = (
        "0\nSECTION\n2\nTABLES\n0\nTABLE\n2\nLAYER\n0\nLAYER\n2\n0\n70\n0\n62\n7\n6\nCONTINUOUS\n0\nENDTAB\n0\nENDSEC\n"
        "0\nSECTION\n2\nENTITIES\n0\nLINE\n8\n0\n10\n0\n20\n0\n11\n10\n21\n0\n0\nENDSEC\n0\nEOF\n"
    )
    assert compare_dxf(tbl_ok, tbl_ok)[0]
    assert not compare_dxf(tbl_ok, tbl_ok.replace("0\nTABLE\n2\nLAYER\n", "0\nTABLE\n"))[0]
    assert not compare_dxf(tbl_ok, tbl_ok.replace("0\nTABLE\n2\nLAYER\n", "0\nTABLE\n2\nLTYPE\n"))[0]

    # 2) DXF LWPOLYLINE vertex pairing & post-vertex constant width 43 (08/dxf-vertex-pairing, 08/dxf-constant-width)
    lw_ok = (
        "0\nSECTION\n2\nENTITIES\n0\nLWPOLYLINE\n8\n0\n90\n2\n70\n0\n"
        "10\n0\n20\n0\n10\n10\n20\n10\n0\nENDSEC\n0\nEOF\n"
    )
    lw_bad_pair = (
        "0\nSECTION\n2\nENTITIES\n0\nLWPOLYLINE\n8\n0\n90\n2\n70\n0\n"
        "10\n0\n42\n0\n10\n10\n20\n0\n20\n10\n0\nENDSEC\n0\nEOF\n"
    )
    assert not compare_dxf(lw_ok, lw_bad_pair)[0]
    lw_w_before = lw_ok.replace("70\n0\n", "70\n0\n43\n10.0\n")
    lw_w_after = lw_ok.replace("20\n10\n", "20\n10\n43\n10.0\n")
    assert compare_dxf(lw_w_before, lw_w_after)[0]
    assert not compare_dxf(lw_ok, lw_w_after)[0]

    # 3) STEP quoted #1 in MANIFOLD_SOLID_BREP name & duplicate entity ID (09/step-quoted-reference, 09/step-duplicate-entity)
    step_ok = (
        "ISO-10303-21;\nHEADER;\n"
        "FILE_DESCRIPTION(('SolidCraft model'),'2;1');\n"
        "FILE_NAME('exported.step','',(''),(''),'SolidCraft','SolidCraft','');\n"
        "FILE_SCHEMA(('AP242_MANAGED_MODEL_BASED_3D_ENGINEERING_MIM_LF'));\n"
        "ENDSEC;\nDATA;\n"
        "#1=APPLICATION_CONTEXT('managed');\n"
        "#2=CLOSED_SHELL('',());\n"
        "#3=MANIFOLD_SOLID_BREP('Plate #1',#2);\n"
        "ENDSEC;\nEND-ISO-10303-21;\n"
    )
    sf_q = tmp_path / "quoted_ref.step"
    sf_q.write_text(step_ok, encoding="utf-8")
    assert validate_step_file(sf_q)[0]
    sf_dup = tmp_path / "dup_id.step"
    sf_dup.write_text(step_ok.replace("DATA;\n", "DATA;\n#1=APPLICATION_CONTEXT('extra');\n"), encoding="utf-8")
    assert not validate_step_file(sf_dup)[0]

    # 4) DXF ELLIPSE minor ratio & directed CCW sweep + SVG strict zero scale + deep URDF
    def _ell(ratio: float = 0.5, start: float = 0.0, end: float = 6.283185307179586) -> str:
        return (
            f"0\nSECTION\n2\nENTITIES\n0\nELLIPSE\n8\nCUT\n10\n0\n20\n0\n30\n0\n"
            f"11\n500\n21\n0\n31\n0\n40\n{ratio}\n41\n{start}\n42\n{end}\n0\nENDSEC\n0\nEOF\n"
        )

    assert compare_dxf(_ell(0.01), _ell(0.01))[0]
    assert not compare_dxf(_ell(0.01), _ell(0.001))[0]
    assert not compare_dxf(_ell(0.01), _ell(0.0))[0]
    assert not compare_dxf(_ell(0.5, 1.0, 0.999), _ell(0.5, 1.0, 1.001))[0]

    assert not compare_svg(
        '<svg xmlns="http://www.w3.org/2000/svg"><g transform="scale(0.000005)"><rect width="100000000" height="100000000"/></g></svg>',
        '<svg xmlns="http://www.w3.org/2000/svg"><g transform="scale(0)"><rect width="100000000" height="100000000"/></g></svg>',
    )[0]

    ru, su = tmp_path / "r.urdf", tmp_path / "s.urdf"
    ru.write_text('<robot name="arm"><link name="base"/></robot>', encoding="utf-8")
    su.write_text('<robot name="arm">' + "<link>" * 1100 + "</link>" * 1100 + "</robot>", encoding="utf-8")
    assert not compare_output_file("arm.urdf", ru, su, Path("cli"))[0]


def test_round10_step_dxf_svg_hardening(tmp_path: Path) -> None:
    import math

    # 1) STEP MANIFOLD_SOLID_BREP exact arg count & CLOSED_SHELL dangling face validation (09/step-structural-validation)
    step_ok = (
        "ISO-10303-21;\nHEADER;\n"
        "FILE_DESCRIPTION(('SolidCraft model'),'2;1');\n"
        "FILE_NAME('exported.step','',(''),(''),'SolidCraft','SolidCraft','');\n"
        "FILE_SCHEMA(('AP242_MANAGED_MODEL_BASED_3D_ENGINEERING_MIM_LF'));\n"
        "ENDSEC;\nDATA;\n"
        "#10=SURFACE();\n"
        "#1=ADVANCED_FACE('',(),#10,.T.);\n"
        "#2=CLOSED_SHELL('',(#1));\n"
        "#3=MANIFOLD_SOLID_BREP('Body1',#2);\n"
        "ENDSEC;\nEND-ISO-10303-21;\n"
    )
    sf_ok = tmp_path / "ok.step"
    sf_ok.write_text(step_ok, encoding="utf-8")
    assert validate_step_file(sf_ok)[0]
    sf_dangling = tmp_path / "dangling.step"
    sf_dangling.write_text(step_ok.replace("(#1)", "(#1,#9999)"), encoding="utf-8")
    assert not validate_step_file(sf_dangling)[0]
    sf_extra = tmp_path / "extra.step"
    sf_extra.write_text(step_ok.replace("('Body1',#2)", "('Body1',#2,42)"), encoding="utf-8")
    assert not validate_step_file(sf_extra)[0]

    # 2) DXF ELLIPSE inside INSERT translation (Audit #10)
    def _blk_ell(x: float) -> str:
        return (
            "0\nSECTION\n2\nBLOCKS\n0\nBLOCK\n2\nPART\n10\n0\n20\n0\n"
            "0\nELLIPSE\n10\n0\n20\n0\n30\n0\n11\n100\n21\n0\n31\n0\n40\n0.5\n41\n0\n42\n6.283185307179586\n"
            f"0\nENDBLK\n0\nENDSEC\n0\nSECTION\n2\nENTITIES\n0\nINSERT\n2\nPART\n10\n{x}\n20\n0\n0\nENDSEC\n0\nEOF\n"
        )

    assert compare_dxf(_blk_ell(0), _blk_ell(0))[0]
    assert not compare_dxf(_blk_ell(0), _blk_ell(1000))[0]

    # 3) SVG tiny arc radius (Audit #12 no ZeroDivisionError) & 6.12e-15 vs 0 coordinate match (Audit #14) while scale(0) fails
    arc_tiny = '<svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0 A1e-200 50 0 0 1 100 0"/></svg>'
    arc_norm = '<svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0 A50 50 0 0 1 100 0"/></svg>'
    assert not compare_svg(arc_norm, arc_tiny)[0]
    eps = format(100 * math.cos(math.pi / 2), ".17g")
    assert compare_svg(
        '<svg xmlns="http://www.w3.org/2000/svg"><path d="M 100 0 L 0 100"/></svg>',
        f'<svg xmlns="http://www.w3.org/2000/svg"><path d="M 100 0 L {eps} 100"/></svg>',
    )[0]
    assert not compare_svg(
        '<svg xmlns="http://www.w3.org/2000/svg"><g transform="scale(0.000005)"><rect width="100" height="100"/></g></svg>',
        '<svg xmlns="http://www.w3.org/2000/svg"><g transform="scale(0)"><rect width="100" height="100"/></g></svg>',
    )[0]


def test_round11_dxf_and_step_strictness(tmp_path: Path) -> None:
    # 1) 06/dxf-duplicate-entities & 06/dxf-entity-case
    base = (
        "0\nSECTION\n2\nENTITIES\n0\nLINE\n8\n0\n10\n0\n20\n0\n11\n10\n21\n0\n0\nENDSEC\n0\nEOF\n"
    )
    dup_ent = "0\nSECTION\n2\nENTITIES\n0\nENDSEC\n" + base
    lower_line = base.replace("0\nLINE\n", "0\nline\n")
    assert compare_dxf(base, base)[0]
    assert not compare_dxf(base, dup_ent)[0]
    assert not compare_dxf(base, lower_line)[0]

    # 2) 08/dxf-record-separators (vertical tab 0x0b) & 08/dxf-spline-fit-count (group 74 mismatch)
    vt_bad = base.replace("10\n0\n", "10\x0b0\n")
    assert not compare_dxf(base, vt_bad)[0]
    spl_ok = (
        "0\nSECTION\n2\nENTITIES\n0\nSPLINE\n100\nAcDbEntity\n8\n0\n100\nAcDbSpline\n"
        "70\n8\n71\n2\n72\n6\n73\n3\n74\n0\n"
        "40\n0\n40\n0\n40\n0\n40\n1\n40\n1\n40\n1\n"
        "10\n0\n20\n0\n10\n5\n20\n5\n10\n10\n20\n0\n0\nENDSEC\n0\nEOF\n"
    )
    assert compare_dxf(spl_ok, spl_ok)[0]
    assert not compare_dxf(spl_ok, spl_ok.replace("74\n0\n", "74\n50\n"))[0]

    # 3) 09/step-dangling-unit: undefined #555 inside complex DATA instance rejected
    step_ok = (
        "ISO-10303-21;\nHEADER;\n"
        "FILE_DESCRIPTION(('SolidCraft model'),'2;1');\n"
        "FILE_NAME('exported.step','',(''),(''),'SolidCraft','SolidCraft','');\n"
        "FILE_SCHEMA(('AP242_MANAGED_MODEL_BASED_3D_ENGINEERING_MIM_LF'));\n"
        "ENDSEC;\nDATA;\n"
        "#5=(LENGTH_UNIT()NAMED_UNIT(*)SI_UNIT(.MILLI.,.METRE.));\n"
        "#6=(NAMED_UNIT(*)PLANE_ANGLE_UNIT()SI_UNIT($,.RADIAN.));\n"
        "#7=(NAMED_UNIT(*)SI_UNIT($,.STERADIAN.)SOLID_ANGLE_UNIT());\n"
        "#9=(GEOMETRIC_REPRESENTATION_CONTEXT(3)GLOBAL_UNIT_ASSIGNED_CONTEXT((#5,#6,#7))REPRESENTATION_CONTEXT('C','3D'));\n"
        "#10=ADVANCED_FACE('',(),#9,.T.);\n"
        "#11=CLOSED_SHELL('',(#10));\n"
        "#12=MANIFOLD_SOLID_BREP('Plate #999',#11);\n"
        "ENDSEC;\nEND-ISO-10303-21;\n"
    )
    sf_ok = tmp_path / "ok_unit.step"
    sf_ok.write_text(step_ok, encoding="utf-8")
    assert validate_step_file(sf_ok)[0]
    sf_bad = tmp_path / "bad_unit.step"
    sf_bad.write_text(step_ok.replace("#5,#6,#7", "#555,#6,#7"), encoding="utf-8")
    assert not validate_step_file(sf_bad)[0]


def test_round12_dxf_header_owner_singleton_gap_and_step_units(tmp_path: Path) -> None:
    # 1) sheet-visibility-singleton: duplicate group 60 on LINE rejected
    rect = (
        "0\nSECTION\n2\nHEADER\n9\n$ACADVER\n1\nAC1015\n9\n$INSUNITS\n70\n4\n0\nENDSEC\n"
        "0\nSECTION\n2\nTABLES\n0\nTABLE\n2\nBLOCK_RECORD\n5\n1\n100\nAcDbSymbolTable\n0\nBLOCK_RECORD\n5\n20\n100\nAcDbSymbolTableRecord\n100\nAcDbBlockTableRecord\n2\n*Model_Space\n0\nENDTAB\n0\nENDSEC\n"
        "0\nSECTION\n2\nENTITIES\n"
        "0\nLINE\n5\n40\n330\n20\n100\nAcDbEntity\n8\nOUTLINE\n100\nAcDbLine\n10\n0.0\n20\n0.0\n11\n90.0\n21\n0.0\n"
        "0\nLINE\n5\n41\n330\n20\n100\nAcDbEntity\n8\nOUTLINE\n100\nAcDbLine\n10\n90.0\n20\n0.0\n11\n90.0\n21\n50.0\n"
        "0\nLINE\n5\n42\n330\n20\n100\nAcDbEntity\n8\nOUTLINE\n100\nAcDbLine\n10\n90.0\n20\n50.0\n11\n0.0\n21\n50.0\n"
        "0\nLINE\n5\n43\n330\n20\n100\nAcDbEntity\n8\nOUTLINE\n100\nAcDbLine\n10\n0.0\n20\n50.0\n11\n0.0\n21\n0.0\n"
        "0\nENDSEC\n0\nEOF\n"
    )
    assert compare_dxf(rect, rect)[0]
    assert not compare_dxf(rect, rect.replace("8\nOUTLINE\n", "8\nOUTLINE\n60\n1\n60\n0\n", 1))[0]
    assert not compare_dxf(rect, rect.replace("8\nOUTLINE\n", "8\nOUTLINE\n60\n0\n60\n1\n", 1))[0]
    # 2) sheet-open-profile: 0.0001 mm corner break rejected; moving BOTH endpoints of a corner together accepted
    assert not compare_dxf(rect, rect.replace("11\n90.0\n21\n0.0", "11\n89.9999\n21\n0.0", 1))[0]
    moved_corner = rect.replace("11\n90.0\n21\n0.0", "11\n89.999\n21\n0.0", 1).replace("10\n90.0\n20\n0.0", "10\n89.999\n20\n0.0", 1)
    assert compare_dxf(rect, moved_corner)[0]
    # 3) drawing-dxf-header & drawing-dxf-owner
    assert not compare_dxf(rect, rect.replace("1\nAC1015\n", "0\nLINE\n"))[0]
    assert not compare_dxf(rect, rect.replace("330\n20\n", "330\nFFFF\n"))[0]
    # 4) 09/step-invalid-entities: LENGTH_UNIT(.SECOND.) and extra arg on CYLINDRICAL_SURFACE rejected
    step_ok = (
        "ISO-10303-21;\nHEADER;\n"
        "FILE_DESCRIPTION(('SolidCraft model'),'2;1');\n"
        "FILE_NAME('exported.step','',(''),(''),'SolidCraft','SolidCraft','');\n"
        "FILE_SCHEMA(('AP242_MANAGED_MODEL_BASED_3D_ENGINEERING_MIM_LF'));\n"
        "ENDSEC;\nDATA;\n"
        "#1=CARTESIAN_POINT('',(0.0,0.0,0.0));\n"
        "#2=DIRECTION('',(0.0,0.0,1.0));\n"
        "#3=DIRECTION('',(1.0,0.0,0.0));\n"
        "#4=AXIS2_PLACEMENT_3D('',#1,#2,#3);\n"
        "#5=(LENGTH_UNIT()NAMED_UNIT(*)SI_UNIT(.MILLI.,.METRE.));\n"
        "#6=CYLINDRICAL_SURFACE('',#4,5.0);\n"
        "#7=ADVANCED_FACE('',(),#6,.T.);\n"
        "#8=CLOSED_SHELL('',(#7));\n"
        "#9=MANIFOLD_SOLID_BREP('Body1',#8);\n"
        "ENDSEC;\nEND-ISO-10303-21;\n"
    )
    sf_ok = tmp_path / "ok_r12.step"
    sf_ok.write_text(step_ok, encoding="utf-8")
    assert validate_step_file(sf_ok)[0]
    sf_sec = tmp_path / "bad_sec.step"
    sf_sec.write_text(step_ok.replace(".METRE.", ".SECOND."), encoding="utf-8")
    assert not validate_step_file(sf_sec)[0]
    sf_cyl = tmp_path / "bad_cyl.step"
    sf_cyl.write_text(step_ok.replace("5.0);", "5.0,0.0);"), encoding="utf-8")
    assert not validate_step_file(sf_cyl)[0]
    # 5) 09/step-point-arity & step-orphan-solid
    sf_pt = tmp_path / "bad_pt.step"
    sf_pt.write_text(step_ok.replace("(0.0,0.0,0.0));", "(0.0,0.0,0.0),1.0);"), encoding="utf-8")
    assert not validate_step_file(sf_pt)[0]
    sf_dir = tmp_path / "bad_dir.step"
    sf_dir.write_text(step_ok.replace("(0.0,0.0,1.0));", "(0.0,0.0,1.0),0.0);"), encoding="utf-8")
    assert not validate_step_file(sf_dir)[0]
    step_prod = step_ok.replace(
        "ENDSEC;\nEND-ISO-10303-21;",
        "#13=APPLICATION_CONTEXT('');\n#17=PRODUCT_CONTEXT('',#13,'');\n#18=PRODUCT('p','p','',(#17));\n#19=PRODUCT_DEFINITION_FORMATION('','',#18);\n"
        "#12=PRODUCT_DEFINITION_CONTEXT('',#13,'');\n#11=PRODUCT_DEFINITION('','',#19,#12);\n#10=PRODUCT_DEFINITION_SHAPE('','',#11);\n"
        "#16=(GEOMETRIC_REPRESENTATION_CONTEXT(3)GLOBAL_UNIT_ASSIGNED_CONTEXT((#5))REPRESENTATION_CONTEXT('3D','3D'));\n"
        "#14=ADVANCED_BREP_SHAPE_REPRESENTATION('p',(#9,#4),#16);\n#15=SHAPE_DEFINITION_REPRESENTATION(#10,#14);\nENDSEC;\nEND-ISO-10303-21;",
    )
    sf_prod_ok = tmp_path / "prod_ok.step"
    sf_prod_ok.write_text(step_prod, encoding="utf-8")
    assert validate_step_file(sf_prod_ok)[0]
    sf_orphan = tmp_path / "prod_orphan.step"
    sf_orphan.write_text(step_prod.replace("(#9,#4)", "(#4)"), encoding="utf-8")
    assert not validate_step_file(sf_orphan)[0]


def test_round14_audit_and_session_fixes(tmp_path: Path) -> None:
    # 1) AUD-050: Invisible DXF INSERT (group 60=1) fails against visible INSERT (group 60=0)
    ins_tpl = (
        "0\nSECTION\n2\nBLOCKS\n0\nBLOCK\n2\nPART\n10\n0\n20\n0\n"
        "0\nCIRCLE\n8\n0\n10\n0\n20\n0\n40\n100\n0\nENDBLK\n0\nENDSEC\n"
        "0\nSECTION\n2\nENTITIES\n0\nINSERT\n8\n0\n60\n{vis}\n2\nPART\n10\n0\n20\n0\n0\nENDSEC\n0\nEOF\n"
    )
    assert not compare_dxf(ins_tpl.format(vis=0), ins_tpl.format(vis=1))[0]

    # 2) AUD-051: Non-uniform INSERT scaling on ELLIPSE changes minor/major ratio
    def _ins_ell(sy: float) -> str:
        return (
            "0\nSECTION\n2\nBLOCKS\n0\nBLOCK\n2\nPART\n10\n0\n20\n0\n"
            "0\nELLIPSE\n8\n0\n10\n0\n20\n0\n30\n0\n11\n100\n21\n0\n31\n0\n40\n0.5\n41\n0\n42\n6.283185307179586\n"
            f"0\nENDBLK\n0\nENDSEC\n0\nSECTION\n2\nENTITIES\n0\nINSERT\n2\nPART\n10\n0\n20\n0\n41\n1\n42\n{sy}\n0\nENDSEC\n0\nEOF\n"
        )

    assert not compare_dxf(_ins_ell(1.0), _ins_ell(0.1))[0]

    # 3) AUD-052: SVG overlapping <g data-kind="view"> paint order preserved (only view_label reordered)
    g1 = '<g data-kind="view" data-object="1"><rect width="500" height="500" fill="white"/></g>'
    g2 = '<g data-kind="view" data-object="2"><circle cx="250" cy="250" r="50" fill="black"/></g>'
    assert not compare_svg(
        f'<svg xmlns="http://www.w3.org/2000/svg">{g1}{g2}</svg>',
        f'<svg xmlns="http://www.w3.org/2000/svg">{g2}{g1}</svg>',
    )[0]
    vl1 = '<g data-kind="view_label" data-object="1"><text x="10" y="10">A</text></g>'
    vl2 = '<g data-kind="view_label" data-object="2"><text x="100" y="10">B</text></g>'
    assert compare_svg(
        f'<svg xmlns="http://www.w3.org/2000/svg">{vl1}{vl2}</svg>',
        f'<svg xmlns="http://www.w3.org/2000/svg">{vl2}{vl1}</svg>',
    )[0]

    # 4) AUD-054: Single MCP JSON-RPC stdio response rejects multi-line pretty-printing
    rpc_obj = {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": "ok"}]}}
    rr, rs = tmp_path / "rpc_r.txt", tmp_path / "rpc_s.txt"
    rr.write_text(json.dumps(rpc_obj) + "\n", encoding="utf-8")
    rs.write_text(json.dumps(rpc_obj, indent=2) + "\n", encoding="utf-8")
    assert not compare_output_file("stdout.txt", rr, rs, Path("cli"))[0]

    # 5) 08/dxf-self-owner: self-owned entity 330 == handle 5 rejected
    dxf_self = (
        "0\nSECTION\n2\nTABLES\n0\nTABLE\n2\nBLOCK_RECORD\n5\n1\n100\nAcDbSymbolTable\n0\nBLOCK_RECORD\n5\n20\n100\nAcDbSymbolTableRecord\n100\nAcDbBlockTableRecord\n2\n*Model_Space\n0\nENDTAB\n0\nENDSEC\n"
        "0\nSECTION\n2\nENTITIES\n0\nLINE\n5\n1F7\n330\n1F7\n8\n0\n10\n0\n20\n0\n11\n10\n21\n0\n0\nENDSEC\n0\nEOF\n"
    )
    assert not compare_dxf(dxf_self.replace("330\n1F7", "330\n20"), dxf_self)[0]

    # 6) 09/step-invalid-oriented-edge & 09/step-schema-validity
    step_edge_ok = (
        "ISO-10303-21;\nHEADER;\n"
        "FILE_DESCRIPTION(('SolidCraft model'),'2;1');\n"
        "FILE_NAME('exported.step','',(''),(''),'SolidCraft','SolidCraft','');\n"
        "FILE_SCHEMA(('AP242_MANAGED_MODEL_BASED_3D_ENGINEERING_MIM_LF { 1 0 10303 442 1 1 4 }'));\n"
        "ENDSEC;\nDATA;\n"
        "#1=CARTESIAN_POINT('',(0.0,0.0,0.0));\n"
        "#2=VERTEX_POINT('',#1);\n"
        "#3=DIRECTION('',(1.0,0.0,0.0));\n"
        "#4=VECTOR('',#3,1.0);\n"
        "#5=LINE('',#1,#4);\n"
        "#6=EDGE_CURVE('',#2,#2,#5,.T.);\n"
        "#7=ORIENTED_EDGE('',*,*,#6,.T.);\n"
        "ENDSEC;\nEND-ISO-10303-21;\n"
    )
    sf_ok = tmp_path / "oe_ok.step"
    sf_ok.write_text(step_edge_ok, encoding="utf-8")
    assert validate_step_file(sf_ok)[0]
    sf_oe_bad = tmp_path / "oe_bad.step"
    sf_oe_bad.write_text(step_edge_ok.replace("*,*,", "42,42,"), encoding="utf-8")
    assert not validate_step_file(sf_oe_bad)[0]
    sf_sch_bad = tmp_path / "sch_bad.step"
    sf_sch_bad.write_text(step_edge_ok.replace("AP242_MANAGED_MODEL_BASED_3D_ENGINEERING_MIM_LF { 1 0 10303 442 1 1 4 }", "NONEXISTENT"), encoding="utf-8")
    assert not validate_step_file(sf_sch_bad)[0]


def test_round16_audit_and_session_fixes(tmp_path: Path) -> None:
    # 1) AUD-052: Overlapping view_label groups preserve paint order; disjoint view_label groups may reorder
    ov_a = '<g data-kind="view_label" data-object="1"><rect x="0" y="0" width="140" height="30" fill="white"/><text x="5" y="20">FRONT</text></g>'
    ov_b = '<g data-kind="view_label" data-object="2"><rect x="0" y="0" width="140" height="30" fill="white"/><text x="5" y="20">BACK</text></g>'
    assert not compare_svg(
        f'<svg xmlns="http://www.w3.org/2000/svg">{ov_a}{ov_b}</svg>',
        f'<svg xmlns="http://www.w3.org/2000/svg">{ov_b}{ov_a}</svg>',
    )[0]
    dj_a = '<g data-kind="view_label" data-object="1"><rect x="0" y="0" width="60" height="20" fill="white"/><text x="5" y="15">FRONT</text></g>'
    dj_b = '<g data-kind="view_label" data-object="2"><rect x="200" y="0" width="60" height="20" fill="white"/><text x="205" y="15">BACK</text></g>'
    assert compare_svg(
        f'<svg xmlns="http://www.w3.org/2000/svg">{dj_a}{dj_b}</svg>',
        f'<svg xmlns="http://www.w3.org/2000/svg">{dj_b}{dj_a}</svg>',
    )[0]

    # 2) AUD-055: Rotating partial elliptical arc by 180° inside INSERT MUST mismatch
    ell_arc = (
        "0\nSECTION\n2\nBLOCKS\n0\nBLOCK\n2\nPART\n10\n0\n20\n0\n"
        "0\nELLIPSE\n8\n0\n10\n0\n20\n0\n30\n0\n11\n100\n21\n0\n31\n0\n40\n0.5\n41\n0.0\n42\n1.57079632679\n"
        "0\nENDBLK\n0\nENDSEC\n"
        "0\nSECTION\n2\nENTITIES\n0\nINSERT\n8\n0\n2\nPART\n10\n0\n20\n0\n50\n{rot}\n0\nENDSEC\n0\nEOF\n"
    )
    assert compare_dxf(ell_arc.format(rot=0), ell_arc.format(rot=0))[0]
    assert not compare_dxf(ell_arc.format(rot=0), ell_arc.format(rot=180))[0]
    assert compare_dxf(ell_arc.format(rot=0), ell_arc.format(rot=360))[0]

    # 3) AUD-056: DXF MTEXT repeated group 3 continuation chunks preserved in physical order
    mtext_dxf = (
        "0\nSECTION\n2\nENTITIES\n0\nMTEXT\n8\n0\n10\n0\n20\n0\n40\n5\n"
        "3\n{c1}\n3\n{c2}\n1\nEND\n0\nENDSEC\n0\nEOF\n"
    )
    assert compare_dxf(mtext_dxf.format(c1="A" * 250, c2="B" * 250), mtext_dxf.format(c1="A" * 250, c2="B" * 250))[0]
    assert not compare_dxf(mtext_dxf.format(c1="A" * 250, c2="B" * 250), mtext_dxf.format(c1="X" * 250, c2="B" * 250))[0]

    # 4) AUD-057: Equivalent URDF joint child ordering matches; changed transform still fails
    urdf_a = (
        '<robot name="r"><link name="a"/><link name="b"/>'
        '<joint name="j" type="fixed"><parent link="a"/><child link="b"/><origin xyz="0 0 1" rpy="0 0 0"/></joint></robot>'
    )
    urdf_b = (
        '<robot name="r"><link name="a"/><link name="b"/>'
        '<joint name="j" type="fixed"><origin xyz="0 0 1" rpy="0 0 0"/><parent link="a"/><child link="b"/></joint></robot>'
    )
    assert compare_urdf(urdf_a, urdf_b)[0]
    assert not compare_urdf(urdf_a, urdf_b.replace('xyz="0 0 1"', 'xyz="0 0 2"'))[0]

    # 5) AUD-058: Equivalent SVG translations/matrices match; singular scale(0) != scale(5e-6)
    s_t1 = '<svg xmlns="http://www.w3.org/2000/svg"><g transform="translate(10)"><path d="M0 0 L10 10"/></g></svg>'
    s_t2 = '<svg xmlns="http://www.w3.org/2000/svg"><g transform="translate(10 0)"><path d="M0 0 L10 10"/></g></svg>'
    s_tm = '<svg xmlns="http://www.w3.org/2000/svg"><g transform="matrix(1 0 0 1 10 0)"><path d="M0 0 L10 10"/></g></svg>'
    assert compare_svg(s_t1, s_t2)[0]
    assert compare_svg(s_t1, s_tm)[0]
    assert not compare_svg(
        '<svg xmlns="http://www.w3.org/2000/svg"><g transform="scale(0)"><path d="M0 0 L10 10"/></g></svg>',
        '<svg xmlns="http://www.w3.org/2000/svg"><g transform="scale(5e-6)"><path d="M0 0 L10 10"/></g></svg>',
    )[0]

    # 6) AUD-059: JSON Schema required-property ordering matches; duplicate required still rejected
    sch1 = {"type": "object", "properties": {"width": {"type": "number"}, "height": {"type": "number"}}, "required": ["width", "height"]}
    sch2 = {"type": "object", "properties": {"width": {"type": "number"}, "height": {"type": "number"}}, "required": ["height", "width"]}
    f1, f2 = tmp_path / "sch1.txt", tmp_path / "sch2.txt"
    f1.write_text(json.dumps(sch1), encoding="utf-8")
    f2.write_text(json.dumps(sch2), encoding="utf-8")
    assert compare_output_file("stdout.txt", f1, f2, Path("cli"))[0]

    # 7) AUD-060: Bare CR MCP stdio stream without LF framing is rejected
    m1, m2 = tmp_path / "mcp_lf.txt", tmp_path / "mcp_cr.txt"
    msg = '{"jsonrpc":"2.0","id":1,"result":{"ok":true}}\n{"jsonrpc":"2.0","id":2,"result":{"ok":true}}\n'
    m1.write_bytes(msg.encode("utf-8"))
    m2.write_bytes(msg.replace("\n", "\r").encode("utf-8"))
    assert not compare_output_file("stdout.txt", m1, m2, Path("cli"))[0]

    # 8) 06/dxf-table-owner: BLOCK_RECORD TABLE header handle 3D is NOT a valid graphical owner
    dxf_tbl_owner = (
        "0\nSECTION\n2\nTABLES\n0\nTABLE\n2\nBLOCK_RECORD\n5\n3D\n"
        "0\nBLOCK_RECORD\n5\n20\n2\n*Model_Space\n0\nENDTAB\n0\nENDSEC\n"
        "0\nSECTION\n2\nENTITIES\n0\nLINE\n5\n100\n330\n{owner}\n8\nOUTLINE\n10\n0\n20\n0\n11\n10\n21\n0\n0\nENDSEC\n0\nEOF\n"
    )
    assert compare_dxf(dxf_tbl_owner.format(owner="20"), dxf_tbl_owner.format(owner="20"))[0]
    assert not compare_dxf(dxf_tbl_owner.format(owner="20"), dxf_tbl_owner.format(owner="3D"))[0]

    # 9) 08/dxf-version-compatibility: R12 (AC1009) with LWPOLYLINE/SPLINE and unknown AC1099 rejected
    dxf_ver = (
        "0\nSECTION\n2\nHEADER\n9\n$ACADVER\n1\n{ver}\n0\nENDSEC\n"
        "0\nSECTION\n2\nENTITIES\n0\nLWPOLYLINE\n5\n10\n100\nAcDbEntity\n8\n0\n100\nAcDbPolyline\n90\n2\n70\n0\n10\n0\n20\n0\n10\n10\n20\n0\n0\nENDSEC\n0\nEOF\n"
    )
    assert compare_dxf(dxf_ver.format(ver="AC1015"), dxf_ver.format(ver="AC1027"))[0]
    assert not compare_dxf(dxf_ver.format(ver="AC1015"), dxf_ver.format(ver="AC1009"))[0]
    assert not compare_dxf(dxf_ver.format(ver="AC1015"), dxf_ver.format(ver="AC1099"))[0]

    # 10) 09/step-schema-validity & 09/step-edge-loop-label (+ VECTOR label)
    step_full = (
        "ISO-10303-21;\nHEADER;\n"
        "FILE_DESCRIPTION(('SolidCraft model'),'2;1');\n"
        "FILE_NAME('exported.step','',(''),(''),'SolidCraft','SolidCraft','');\n"
        "FILE_SCHEMA(('AUTOMOTIVE_DESIGN { 1 0 10303 214 1 1 1 1 }'));\n"
        "ENDSEC;\nDATA;\n"
        "#1=CARTESIAN_POINT('',(0.0,0.0,0.0));\n"
        "#2=VERTEX_POINT('',#1);\n"
        "#3=DIRECTION('',(1.0,0.0,0.0));\n"
        "#4=VECTOR('',#3,1.0);\n"
        "#5=LINE('',#1,#4);\n"
        "#6=EDGE_CURVE('',#2,#2,#5,.T.);\n"
        "#7=ORIENTED_EDGE('',*,*,#6,.T.);\n"
        "#8=EDGE_LOOP('',(#7));\n"
        "ENDSEC;\nEND-ISO-10303-21;\n"
    )
    s_ok = tmp_path / "r16_ok.step"
    s_ok.write_text(step_full, encoding="utf-8")
    assert validate_step_file(s_ok)[0]
    for tag, mut in [
        ("bad_prefix", step_full.replace("AUTOMOTIVE_DESIGN { 1 0 10303 214 1 1 1 1 }", "AP214_NONEXISTENT")),
        ("bad_el", step_full.replace("EDGE_LOOP('',", "EDGE_LOOP(42,")),
        ("bad_vec", step_full.replace("VECTOR('',#3,1.0)", "VECTOR(42,#3,1.0)")),
    ]:
        p = tmp_path / f"{tag}.step"
        p.write_text(mut, encoding="utf-8")
        assert not validate_step_file(p)[0], tag


def test_round17_dxf_and_step_typed_ref_fixes(tmp_path: Path) -> None:
    # 1) 06/dxf-space-owner: *Paper_Space owner (21) with model-space entity (67 absent/0) rejected
    dxf_sp = (
        "0\nSECTION\n2\nHEADER\n9\n$ACADVER\n1\nAC1015\n0\nENDSEC\n"
        "0\nSECTION\n2\nTABLES\n0\nTABLE\n2\nBLOCK_RECORD\n5\n3D\n100\nAcDbSymbolTable\n"
        "0\nBLOCK_RECORD\n5\n20\n100\nAcDbSymbolTableRecord\n100\nAcDbBlockTableRecord\n2\n*Model_Space\n"
        "0\nBLOCK_RECORD\n5\n21\n100\nAcDbSymbolTableRecord\n100\nAcDbBlockTableRecord\n2\n*Paper_Space\n"
        "0\nENDTAB\n0\nENDSEC\n"
        "0\nSECTION\n2\nENTITIES\n0\nLINE\n5\n100\n330\n{owner}\n100\nAcDbEntity\n8\nOUTLINE\n100\nAcDbLine\n10\n0\n20\n0\n11\n10\n21\n0\n0\nENDSEC\n0\nEOF\n"
    )
    assert compare_dxf(dxf_sp.format(owner="20"), dxf_sp.format(owner="20"))[0]
    assert not compare_dxf(dxf_sp.format(owner="20"), dxf_sp.format(owner="21"))[0]

    # 2) 06/dxf-line-subclass & 08/dxf-subclass: misspelled or missing subclass markers rejected in AC1015
    assert not compare_dxf(dxf_sp.format(owner="20"), dxf_sp.format(owner="20").replace("AcDbLine", "AcDbNonexistent"))[0]
    dxf_lw = (
        "0\nSECTION\n2\nHEADER\n9\n$ACADVER\n1\nAC1015\n0\nENDSEC\n"
        "0\nSECTION\n2\nENTITIES\n0\nLWPOLYLINE\n5\n1F7\n100\nAcDbEntity\n8\n0\n100\nAcDbPolyline\n90\n2\n70\n0\n10\n0\n20\n0\n10\n10\n20\n0\n0\nENDSEC\n0\nEOF\n"
    )
    assert compare_dxf(dxf_lw, dxf_lw)[0]
    assert not compare_dxf(dxf_lw, dxf_lw.replace("100\nAcDbPolyline\n", ""))[0]
    assert not compare_dxf(dxf_lw, dxf_lw.replace("AcDbPolyline", "AcDbPollyline"))[0]

    # 3) 08/dxf-handle-cardinality: null handle 0 or duplicate group 5 on same entity rejected
    assert not compare_dxf(dxf_lw, dxf_lw.replace("5\n1F7\n", "5\n0\n"))[0]
    assert not compare_dxf(dxf_lw, dxf_lw.replace("5\n1F7\n", "5\n1F7\n5\n1F7A\n"))[0]
    assert not compare_dxf(dxf_lw, dxf_lw.replace("5\n1F7\n", ""))[0]

    # 4) 09/step-representation-references: CARTESIAN_POINT rejected as representation context or shape definition
    step_rep = (
        "ISO-10303-21;\nHEADER;\n"
        "FILE_DESCRIPTION(('SolidCraft model'),'2;1');\n"
        "FILE_NAME('exported.step','',(''),(''),'SolidCraft','SolidCraft','');\n"
        "FILE_SCHEMA(('AUTOMOTIVE_DESIGN { 1 0 10303 214 1 1 1 1 }'));\n"
        "ENDSEC;\nDATA;\n"
        "#9=( GEOMETRIC_REPRESENTATION_CONTEXT(3) GLOBAL_UNIT_ASSIGNED_CONTEXT((#1)) REPRESENTATION_CONTEXT('3D','3D') );\n"
        "#1=( LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.) );\n"
        "#10=CARTESIAN_POINT('',(0.0,0.0,0.0));\n"
        "#11=ADVANCED_FACE('',(),#10,.T.);\n"
        "#12=CLOSED_SHELL('',(#11));\n"
        "#13=MANIFOLD_SOLID_BREP('Body',#12);\n"
        "#20=APPLICATION_CONTEXT('');\n"
        "#21=PRODUCT_CONTEXT('',#20,'');\n"
        "#22=PRODUCT('p','p','',(#21));\n"
        "#23=PRODUCT_DEFINITION_FORMATION('','',#22);\n"
        "#24=PRODUCT_DEFINITION_CONTEXT('',#20,'');\n"
        "#25=PRODUCT_DEFINITION('','',#23,#24);\n"
        "#17=PRODUCT_DEFINITION_SHAPE('','',#25);\n"
        "#18=ADVANCED_BREP_SHAPE_REPRESENTATION('',(#13),#9);\n"
        "#19=SHAPE_DEFINITION_REPRESENTATION(#17,#18);\n"
        "ENDSEC;\nEND-ISO-10303-21;\n"
    )
    sr_ok = tmp_path / "sr_ok.step"
    sr_ok.write_text(step_rep, encoding="utf-8")
    assert validate_step_file(sr_ok)[0]
    sr_bad_ctx = tmp_path / "sr_bad_ctx.step"
    sr_bad_ctx.write_text(step_rep.replace("(#13),#9);", "(#13),#10);"), encoding="utf-8")
    assert not validate_step_file(sr_bad_ctx)[0]
    sr_bad_def = tmp_path / "sr_bad_def.step"
    sr_bad_def.write_text(step_rep.replace("(#17,#18);", "(#10,#18);"), encoding="utf-8")
    assert not validate_step_file(sr_bad_def)[0]


def test_round18_audit_and_coverage_fixes(tmp_path: Path) -> None:
    # 1) AUD-056: Nested DXF INSERT preserves outer scale on a nonuniformly scaled CIRCLE
    def _nested_dxf(outer_sc: float) -> str:
        return (
            "0\nSECTION\n2\nBLOCKS\n"
            "0\nBLOCK\n2\nA\n10\n0\n20\n0\n"
            "0\nCIRCLE\n8\n0\n10\n0\n20\n0\n40\n100\n0\nENDBLK\n"
            "0\nBLOCK\n2\nB\n10\n0\n20\n0\n"
            "0\nINSERT\n8\n0\n2\nA\n10\n0\n20\n0\n41\n1\n42\n0.5\n0\nENDBLK\n0\nENDSEC\n"
            f"0\nSECTION\n2\nENTITIES\n0\nINSERT\n8\n0\n2\nB\n10\n0\n20\n0\n41\n{outer_sc}\n42\n{outer_sc}\n0\nENDSEC\n0\nEOF\n"
        )
    assert compare_dxf(_nested_dxf(1.0), _nested_dxf(1.0))[0]
    assert not compare_dxf(_nested_dxf(1.0), _nested_dxf(10.0))[0]

    # 2) AUD-057: URDF zero inertia tensor on small cube (1.5e-5 vs 0) rejected
    urdf_in = (
        '<robot name="r"><link name="b">'
        '<inertial><mass value="0.1"/>'
        '<inertia ixx="0.000015" ixy="0" ixz="0" iyy="0.000015" iyz="0" izz="0.000015"/></inertial>'
        '</link></robot>'
    )
    assert compare_urdf(urdf_in, urdf_in)[0]
    assert not compare_urdf(urdf_in, urdf_in.replace("0.000015", "0"))[0]

    # 3) AUD-058: Exact numeric/integer constraints in JSON Schema + drawing report ID normalization preserved
    sch_ok = {
        "inputSchema": {
            "type": "object",
            "properties": {
                "origin": {"type": "array", "minItems": 3, "maxItems": 3},
                "radius": {"type": "number", "exclusiveMinimum": 0},
            },
            "required": ["origin", "radius"],
        }
    }
    sch_reordered = json.loads(json.dumps(sch_ok))
    sch_reordered["inputSchema"]["required"].reverse()
    assert compare_json(json.dumps(sch_ok), json.dumps(sch_reordered))
    sch_bad_int = json.loads(json.dumps(sch_ok))
    sch_bad_int["inputSchema"]["properties"]["origin"]["maxItems"] = 2.9999
    assert not compare_json(json.dumps(sch_ok), json.dumps(sch_bad_int))
    sch_bad_min = json.loads(json.dumps(sch_ok))
    sch_bad_min["inputSchema"]["properties"]["radius"]["exclusiveMinimum"] = -0.000009
    assert not compare_json(json.dumps(sch_ok), json.dumps(sch_bad_min))

    # Drawing report with `"properties": {}` MUST still normalize base36 sheet/view IDs!
    drw_a = json.dumps({"sheet": "3vdmdzvp8v0v0", "properties": {}, "views": [{"id": "3vdmdzvp8v0v1"}]})
    drw_b = json.dumps({"sheet": "dqbm4v6r03et4", "properties": {}, "views": [{"id": "dqbm4v6r03et5"}]})
    drw_mismatch = json.dumps({"sheet": "dqbm4v6r03et4", "properties": {}, "views": [{"id": "dqbm4v6r03et4"}]})
    assert compare_json(drw_a, drw_b)
    assert not compare_json(drw_a, drw_mismatch)

    # 4) AUD-059: Equivalent URDF <link> child role order (visual vs collision) accepted
    u_vc = '<robot name="r"><link name="a"><visual><geometry><box size="1 1 1"/></geometry></visual><collision><geometry><box size="1 1 1"/></geometry></collision></link></robot>'
    u_cv = '<robot name="r"><link name="a"><collision><geometry><box size="1 1 1"/></geometry></collision><visual><geometry><box size="1 1 1"/></geometry></visual></link></robot>'
    assert compare_urdf(u_vc, u_cv)[0]

    # 5) AUD-060: Explicit SVG px units match equivalent unitless user units; physical units stay distinct
    s_u = '<svg xmlns="http://www.w3.org/2000/svg" width="500" height="500"><path stroke-width="1" d="M0 0 L10 10"/></svg>'
    s_px = '<svg xmlns="http://www.w3.org/2000/svg" width="500px" height="500px"><path stroke-width="1px" d="M0 0 L10 10"/></svg>'
    s_mm = '<svg xmlns="http://www.w3.org/2000/svg" width="500mm" height="500mm"><path stroke-width="1" d="M0 0 L10 10"/></svg>'
    assert compare_svg(s_u, s_px)[0]
    assert not compare_svg(s_u, s_mm)[0]

    # 6) Dict-valued *_ms profiling maps (kernel-cases work.self_ms) mask finite non-negative timings without erasing keys
    kc_a = json.dumps({"status": "pass", "work": {"calls": {"doc": 5}, "self_ms": {"doc evaluate": 1.6, "solid.box": 4.7}}})
    kc_b = json.dumps({"status": "pass", "work": {"calls": {"doc": 5}, "self_ms": {"doc evaluate": 0.9, "solid.box": 0.3}}})
    kc_bad_val = json.dumps({"status": "pass", "work": {"calls": {"doc": 5}, "self_ms": {"doc evaluate": -1.0, "solid.box": 0.3}}})
    kc_bad_key = json.dumps({"status": "pass", "work": {"calls": {"doc": 5}, "self_ms": {"doc evaluate": 0.9}}})
    assert compare_json(kc_a, kc_b)
    assert not compare_json(kc_a, kc_bad_val)
    assert not compare_json(kc_a, kc_bad_key)

    # 7) Cached vs re-evaluated .sc timeline entries: ms=null matches finite non-negative ms float (rejects negative/string)
    tl_cached = json.dumps({"timeline": [{"id": 1, "name": "Box1", "ms": None, "error": None}]})
    tl_reeval = json.dumps({"timeline": [{"id": 1, "name": "Box1", "ms": 1.939625, "error": None}]})
    tl_bad = json.dumps({"timeline": [{"id": 1, "name": "Box1", "ms": -1.0, "error": None}]})
    assert compare_json(tl_cached, tl_reeval)
    assert not compare_json(tl_cached, tl_bad)


def test_round19_audit_fixes(tmp_path: Path) -> None:
    # 1) AUD-067: Schema non-negative integer keywords accept integral float 3.0 == 3 (still reject 2.9999/bool),
    #    and properties literally named "maxItems" inside properties/{...} are compared as subschemas, not keywords!
    sch_ref = {
        "inputSchema": {
            "type": "object",
            "properties": {
                "origin": {"type": "array", "minItems": 3, "maxItems": 3},
                "maxItems": {"type": "integer", "minimum": 1},
            },
        }
    }
    sch_eq = {
        "inputSchema": {
            "type": "object",
            "properties": {
                "origin": {"type": "array", "minItems": 3.0, "maxItems": 3.0},
                "maxItems": {"type": "integer", "minimum": 1.0},
            },
        }
    }
    sch_bad_frac = json.loads(json.dumps(sch_ref))
    sch_bad_frac["inputSchema"]["properties"]["origin"]["maxItems"] = 2.9999
    sch_bad_bool = json.loads(json.dumps(sch_ref))
    sch_bad_bool["inputSchema"]["properties"]["origin"]["minItems"] = True
    assert compare_json(json.dumps(sch_ref), json.dumps(sch_eq))
    assert not compare_json(json.dumps(sch_ref), json.dumps(sch_bad_frac))
    assert not compare_json(json.dumps(sch_ref), json.dumps(sch_bad_bool))

    # 2) AUD-068: Equivalent SVG paint color representations (black/#000/#000000/rgb(0,0,0), white/#fff, steelblue) match;
    #    distinct colors and none/currentColor remain strictly distinct.
    s_hex = '<svg xmlns="http://www.w3.org/2000/svg"><rect fill="#ffffff" stroke="#000000" width="10" height="10"/><path stroke="#4682b4" d="M0 0 L5 5"/></svg>'
    s_named = '<svg xmlns="http://www.w3.org/2000/svg"><rect fill="white" stroke="black" width="10" height="10"/><path stroke="steelblue" d="M0 0 L5 5"/></svg>'
    s_rgb = '<svg xmlns="http://www.w3.org/2000/svg"><rect fill="rgb(255, 255, 255)" stroke="#000" width="10" height="10"/><path stroke="rgb(70,130,180)" d="M0 0 L5 5"/></svg>'
    s_diff = '<svg xmlns="http://www.w3.org/2000/svg"><rect fill="white" stroke="red" width="10" height="10"/><path stroke="steelblue" d="M0 0 L5 5"/></svg>'
    s_none = '<svg xmlns="http://www.w3.org/2000/svg"><rect fill="none" stroke="black" width="10" height="10"/><path stroke="steelblue" d="M0 0 L5 5"/></svg>'
    assert compare_svg(s_hex, s_named)[0]
    assert compare_svg(s_hex, s_rgb)[0]
    assert not compare_svg(s_hex, s_diff)[0]
    assert not compare_svg(s_hex, s_none)[0]

    # 3) AUD-069: URDF omitted <origin> or omitted xyz/rpy matches explicit identity <origin xyz="0 0 0" rpy="0 0 0"/>;
    #    non-zero origin still rejected!
    u_explicit = (
        '<robot name="r"><link name="a">'
        '<inertial><origin xyz="0 0 0" rpy="0 0 0"/><mass value="1"/></inertial>'
        '<visual><origin xyz="0 0 0" rpy="0 0 0"/><geometry><box size="1 1 1"/></geometry></visual>'
        '</link><link name="b"/><joint name="j" type="fixed">'
        '<origin xyz="0 0 0" rpy="0 0 0"/><parent link="a"/><child link="b"/></joint></robot>'
    )
    u_omitted = (
        '<robot name="r"><link name="a">'
        '<inertial><origin xyz="0 0 0"/><mass value="1"/></inertial>'
        '<visual><geometry><box size="1 1 1"/></geometry></visual>'
        '</link><link name="b"/><joint name="j" type="fixed">'
        '<parent link="a"/><child link="b"/></joint></robot>'
    )
    u_shifted = u_explicit.replace('xyz="0 0 0" rpy="0 0 0"/><parent', 'xyz="1 0 0" rpy="0 0 0"/><parent')
    assert compare_urdf(u_explicit, u_omitted)[0]
    assert not compare_urdf(u_explicit, u_shifted)[0]


def test_round20_audit_fixes(tmp_path: Path) -> None:
    # 1) AUD-067 & AUD-065: Distinct JSON-RPC error.code (-32601 vs -32602) rejected in both JSON and NDJSON;
    #    missing trailing LF on MCP stdio JSON-RPC response rejected when reference is LF-terminated.
    rpc_a = '{"jsonrpc":"2.0","id":1,"error":{"code":-32601,"message":"Unknown command"}}\n'
    rpc_b = rpc_a.replace("-32601", "-32602")
    assert not compare_json(rpc_a, rpc_b)
    r_f, s_f, s_nolf = tmp_path / "r.txt", tmp_path / "s.txt", tmp_path / "s_nolf.txt"
    r_f.write_bytes(rpc_a.encode("utf-8"))
    s_f.write_bytes(rpc_b.encode("utf-8"))
    s_nolf.write_bytes(rpc_a.rstrip("\n").encode("utf-8"))
    assert not compare_output_file("stdout.txt", r_f, s_f, Path("cli"))[0]
    assert not compare_output_file("stdout.txt", r_f, s_nolf, Path("cli"))[0]

    # 2) AUD-068: Equivalent SVG stroke-dasharray formatting (5,3 == 5 3 == 5.0, 3.0 == 5px 3px) accepted; distinct rejected
    s_da = '<svg xmlns="http://www.w3.org/2000/svg"><path stroke="#000" stroke-dasharray="5,3" d="M10 10 L400 400"/></svg>'
    assert compare_svg(s_da, s_da.replace("5,3", "5 3"))[0]
    assert compare_svg(s_da, s_da.replace("5,3", "5.0, 3.0"))[0]
    assert compare_svg(s_da, s_da.replace("5,3", "5px 3px"))[0]
    assert not compare_svg(s_da, s_da.replace("5,3", "3,5"))[0]
    assert not compare_svg(s_da, s_da.replace("5,3", "none"))[0]

    # 3) AUD-061: SVG view_label bounds include stroke-width so a thick occluding line preserves paint order
    vl_line = '<g data-kind="view_label" data-object="1"><line x1="0" y1="200" x2="200" y2="200" stroke="white" stroke-width="120"/></g>'
    vl_text = '<g data-kind="view_label" data-object="2"><text x="20" y="240" fill="black">A</text></g>'
    assert not compare_svg(
        f'<svg xmlns="http://www.w3.org/2000/svg">{vl_line}{vl_text}</svg>',
        f'<svg xmlns="http://www.w3.org/2000/svg">{vl_text}{vl_line}</svg>',
    )[0]

    # 4) AUD-062: DXF BYBLOCK color (62=0) inherits parent INSERT color (red vs blue must mismatch)
    def _byblock_dxf(ins_col: int) -> str:
        return (
            "0\nSECTION\n2\nBLOCKS\n0\nBLOCK\n2\nB\n10\n0\n20\n0\n"
            "0\nCIRCLE\n8\n0\n62\n0\n10\n0\n20\n0\n40\n10\n0\nENDBLK\n0\nENDSEC\n"
            f"0\nSECTION\n2\nENTITIES\n0\nINSERT\n8\n0\n62\n{ins_col}\n2\nB\n10\n0\n20\n0\n0\nENDSEC\n0\nEOF\n"
        )
    assert compare_dxf(_byblock_dxf(1), _byblock_dxf(1))[0]
    assert not compare_dxf(_byblock_dxf(1), _byblock_dxf(5))[0]

    # 5) AUD-063: Tiny DXF elliptical arc (0..5e-7) must NOT collapse into a full turn (0..2pi)
    def _ell_arc(end_p: float) -> str:
        return (
            "0\nSECTION\n2\nENTITIES\n0\nELLIPSE\n8\n0\n10\n0\n20\n0\n30\n0\n"
            f"11\n100\n21\n0\n31\n0\n40\n0.5\n41\n0\n42\n{end_p}\n0\nENDSEC\n0\nEOF\n"
        )
    assert not compare_dxf(_ell_arc(6.283185307179586), _ell_arc(0.0000005))[0]

    # 6) AUD-069: Infinite URDF inertia components rejected
    urdf_in = '<robot name="r"><link name="b"><inertial><mass value="0.1"/><inertia ixx="0.000015" ixy="0" ixz="0" iyy="0.000015" iyz="0" izz="0.000015"/></inertial></link></robot>'
    assert not compare_urdf(urdf_in, urdf_in.replace("0.000015", "inf"))[0]
    assert not compare_urdf(urdf_in, urdf_in.replace("0.000015", "1e309"))[0]

    # 7) AUD-070: DXF dispatch via compare_output_file preserves raw bytes so bare CR is rejected
    dxf_lf = "0\nSECTION\n2\nENTITIES\n0\nCIRCLE\n8\n0\n10\n0\n20\n0\n40\n10\n0\nENDSEC\n0\nEOF\n"
    dr, ds = tmp_path / "r.dxf", tmp_path / "s.dxf"
    dr.write_bytes(dxf_lf.encode("utf-8"))
    ds.write_bytes(dxf_lf.replace("\n", "\r").encode("utf-8"))
    assert not compare_output_file("out.dxf", dr, ds, Path("cli"))[0]

    # 8) AUD-064: _verify_export_byte_reports also validates structured JSON in stdout.txt
    svg_f = tmp_path / "out.svg"
    svg_f.write_text('<svg xmlns="http://www.w3.org/2000/svg"/>', encoding="utf-8")
    out_ok = tmp_path / "stdout.txt"
    out_ok.write_text(json.dumps({"path": str(svg_f), "bytes": svg_f.stat().st_size}), encoding="utf-8")
    assert _verify_export_byte_reports({"out.svg": svg_f, "stdout.txt": out_ok})[0]
    out_bad = tmp_path / "stdout_bad.txt"
    out_bad.write_text(json.dumps({"path": str(svg_f), "bytes": 1}), encoding="utf-8")
    assert not _verify_export_byte_reports({"out.svg": svg_f, "stdout.txt": out_bad})[0]


def test_round22_audit_fixes(tmp_path: Path) -> None:
    # 1) AUD-061: DXF broken semicircular LINE+ARC profile (0.008mm gap) rejected; moving both endpoints together accepted
    semi = (
        "0\nSECTION\n2\nENTITIES\n"
        "0\nLINE\n8\n0\n10\n-50\n20\n0\n30\n0\n11\n50\n21\n0\n31\n0\n"
        "0\nARC\n8\n0\n10\n0\n20\n0\n30\n0\n40\n50\n50\n0\n51\n180\n"
        "0\nENDSEC\n0\nEOF\n"
    )
    assert compare_dxf(semi, semi)[0]
    assert not compare_dxf(semi, semi.replace("11\n50\n", "11\n49.992\n"))[0]
    # Moving both LINE end and ARC radius together (closed at x=49.995, -49.995) stays closed and within 0.01 tol
    both_moved = semi.replace("10\n-50\n", "10\n-49.995\n").replace("11\n50\n", "11\n49.995\n").replace("40\n50\n", "40\n49.995\n")
    assert compare_dxf(semi, both_moved)[0]

    # 2) AUD-063: SVG inline presentation style == presentation attributes (with precedence) & identity transform elision
    svg_attr = '<svg xmlns="http://www.w3.org/2000/svg" width="500" height="500"><path fill="none" stroke="black" stroke-width="2" d="M10 10L300 300"/></svg>'
    svg_style = '<svg xmlns="http://www.w3.org/2000/svg" width="500" height="500"><path style="fill:none;stroke:black;stroke-width:2" d="M10 10L300 300"/></svg>'
    svg_id_tf = '<svg xmlns="http://www.w3.org/2000/svg" width="500" height="500"><path transform="translate(0 0)" fill="none" stroke="black" stroke-width="2" d="M10 10L300 300"/></svg>'
    svg_override = '<svg xmlns="http://www.w3.org/2000/svg" width="500" height="500"><path stroke="red" style="fill:none;stroke:black;stroke-width:2" d="M10 10L300 300"/></svg>'
    svg_moved = '<svg xmlns="http://www.w3.org/2000/svg" width="500" height="500"><path transform="translate(5 0)" fill="none" stroke="black" stroke-width="2" d="M10 10L300 300"/></svg>'
    svg_bad_col = '<svg xmlns="http://www.w3.org/2000/svg" width="500" height="500"><path style="fill:none;stroke:red;stroke-width:2" d="M10 10L300 300"/></svg>'
    assert compare_svg(svg_attr, svg_style)[0]
    assert compare_svg(svg_attr, svg_id_tf)[0]
    assert compare_svg(svg_attr, svg_override)[0]
    assert not compare_svg(svg_attr, svg_moved)[0]
    assert not compare_svg(svg_attr, svg_bad_col)[0]

    # 3) AUD-064 & AUD-065: URDF byte report variable-size normalization + MCP TextContent nested byte-report validation
    assert compare_json(
        json.dumps({"path": "/tmp/part.urdf", "bytes": 46}),
        json.dumps({"path": "/tmp/part.urdf", "bytes": 51}),
    )
    png_f = tmp_path / "sheet.png"
    png_f.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 50)
    mcp_ok = tmp_path / "mcp_ok.txt"
    mcp_ok.write_text(
        json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": json.dumps({"path": str(png_f), "bytes": png_f.stat().st_size})}]}}) + "\n",
        encoding="utf-8",
    )
    mcp_bad = tmp_path / "mcp_bad.txt"
    mcp_bad.write_text(
        json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": json.dumps({"path": str(png_f), "bytes": 1})}]}}) + "\n",
        encoding="utf-8",
    )
    assert _verify_export_byte_reports({"stdout.txt": mcp_ok, "sheet.png": png_f})[0]
    assert not _verify_export_byte_reports({"stdout.txt": mcp_bad, "sheet.png": png_f})[0]


def test_round23_audit_fixes(tmp_path: Path) -> None:
    # 1) AUD-061: DXF INSERT normal (0,0,-1) reverses X; INSERT Z shifts LWPOLYLINE elevation (38)
    def _ins_norm(nz: float) -> str:
        return (
            "0\nSECTION\n2\nBLOCKS\n0\nBLOCK\n2\nB\n10\n0\n20\n0\n"
            "0\nLINE\n8\n0\n10\n10\n20\n10\n30\n0\n11\n110\n21\n20\n31\n0\n0\nENDBLK\n0\nENDSEC\n"
            f"0\nSECTION\n2\nENTITIES\n0\nINSERT\n8\n0\n2\nB\n10\n0\n20\n0\n30\n0\n210\n0\n220\n0\n230\n{nz}\n0\nENDSEC\n0\nEOF\n"
        )
    assert compare_dxf(_ins_norm(1), _ins_norm(1))[0]
    assert not compare_dxf(_ins_norm(1), _ins_norm(-1))[0]

    def _ins_elev(z: float) -> str:
        return (
            "0\nSECTION\n2\nBLOCKS\n0\nBLOCK\n2\nP\n10\n0\n20\n0\n"
            "0\nLWPOLYLINE\n8\n0\n90\n4\n70\n1\n10\n0\n20\n0\n10\n100\n20\n0\n10\n100\n20\n50\n10\n0\n20\n50\n0\nENDBLK\n0\nENDSEC\n"
            f"0\nSECTION\n2\nENTITIES\n0\nINSERT\n8\n0\n2\nP\n10\n0\n20\n0\n30\n{z}\n0\nENDSEC\n0\nEOF\n"
        )
    assert compare_dxf(_ins_elev(0), _ins_elev(0))[0]
    assert not compare_dxf(_ins_elev(0), _ins_elev(100))[0]

    # 2) AUD-062: Non-uniform DXF INSERT scaling on curved LWPOLYLINE (bulge=1) scales sagitta
    def _ins_bulge(sy: float) -> str:
        return (
            "0\nSECTION\n2\nBLOCKS\n0\nBLOCK\n2\nC\n10\n0\n20\n0\n"
            "0\nLWPOLYLINE\n8\n0\n90\n2\n70\n0\n10\n0\n20\n0\n42\n1\n10\n100\n20\n0\n0\nENDBLK\n0\nENDSEC\n"
            f"0\nSECTION\n2\nENTITIES\n0\nINSERT\n8\n0\n2\nC\n10\n0\n20\n0\n41\n1\n42\n{sy}\n0\nENDSEC\n0\nEOF\n"
        )
    assert compare_dxf(_ins_bulge(10), _ins_bulge(10))[0]
    assert not compare_dxf(_ins_bulge(1), _ins_bulge(10))[0]
    assert not compare_dxf(_ins_bulge(5), _ins_bulge(10))[0]

    # 3) AUD-063: URDF omitted <mesh scale> defaults to "1 1 1"; scale "2 2 2" still fails
    u_mesh = '<robot name="r"><link name="a"><visual><geometry><mesh filename="base.stl"/></geometry></visual></link></robot>'
    assert compare_urdf(u_mesh, u_mesh.replace('base.stl"', 'base.stl" scale="1 1 1"'))[0]
    assert not compare_urdf(u_mesh, u_mesh.replace('base.stl"', 'base.stl" scale="2 2 2"'))[0]

    # 4) AUD-064: SVG omitted opacity matches opacity="1" / "100%"; opacity="0" or "0.5" rejected
    s_rect = '<svg xmlns="http://www.w3.org/2000/svg"><rect width="200" height="300"/></svg>'
    assert compare_svg(s_rect, s_rect.replace("/>", ' opacity="1"/>'))[0]
    assert compare_svg(s_rect, s_rect.replace("/>", ' opacity="100%"/>'))[0]
    assert not compare_svg(s_rect, s_rect.replace("/>", ' opacity="0"/>'))[0]
    assert not compare_svg(s_rect, s_rect.replace("/>", ' opacity="0.5"/>'))[0]

    # 5) AUD-065: SVG & URDF dispatch honors XML encoding declarations (mismatched UTF-16 decl rejected; true UTF-16 accepted)
    r_svg, s_bad_enc, s_u16 = tmp_path / "r.svg", tmp_path / "bad.svg", tmp_path / "u16.svg"
    r_svg.write_bytes(s_rect.encode("utf-8"))
    s_bad_enc.write_bytes(b'<?xml version="1.0" encoding="UTF-16"?>' + s_rect.encode("utf-8"))
    s_u16.write_bytes(('<?xml version="1.0" encoding="UTF-16"?>' + s_rect).encode("utf-16"))
    assert not compare_output_file("drawing.svg", r_svg, s_bad_enc, Path("cli"))[0]
    assert compare_output_file("drawing.svg", r_svg, s_u16, Path("cli"))[0]

    r_urdf, s_u16_urdf = tmp_path / "r.urdf", tmp_path / "u16.urdf"
    r_urdf.write_bytes(u_mesh.encode("utf-8"))
    s_u16_urdf.write_bytes(('<?xml version="1.0" encoding="UTF-16"?>' + u_mesh).encode("utf-16"))
    assert compare_output_file("bot.urdf", r_urdf, s_u16_urdf, Path("cli"))[0]

    # 6) AUD-066: Topology counts (faces/edges/vertices) require exact integer equality (no measurement tolerance!)
    topo_a = json.dumps({"bodies": [{"faces": 20000, "edges": 30000, "vertices": 10002, "volume": 1000.0}]})
    topo_b = json.dumps({"bodies": [{"faces": 20002, "edges": 30003, "vertices": 10003, "volume": 1000.0}]})
    topo_float = json.dumps({"bodies": [{"faces": 6.0001, "edges": 12, "vertices": 8}]})
    topo_int = json.dumps({"bodies": [{"faces": 6, "edges": 12, "vertices": 8}]})
    assert not compare_json(topo_a, topo_b)
    assert not compare_json(topo_int, topo_float)

    # 7) AUD-067: MCP stdio rejects extraneous blank lines around JSON-RPC frames
    rpc_clean = '{"jsonrpc":"2.0","id":1,"result":{"ok":true}}\n'
    rpc_blank = "\n" + rpc_clean + "\n"
    rc_f, rb_f = tmp_path / "rc.txt", tmp_path / "rb.txt"
    rc_f.write_bytes(rpc_clean.encode("utf-8"))
    rb_f.write_bytes(rpc_blank.encode("utf-8"))
    assert not compare_output_file("stdout.txt", rc_f, rb_f, Path("cli"))[0]

    # 8) AUD-068: Oversized integer (>4300 digits) returns controlled False instead of raising ValueError
    huge_f = tmp_path / "stdout.txt"
    huge_f.write_text('{"volume":' + ("1" * 5000) + "}", encoding="utf-8")
    ok_h, why_h = _verify_export_byte_reports({"stdout.txt": huge_f})
    assert not ok_h and "invalid_json_value" in why_h


def test_round24_audit_fixes(tmp_path: Path) -> None:
    # 1) AUD-061: Unsupported XML encodings (unknown encoding / Shift_JIS) return controlled False, never raise
    svg_ok = '<svg xmlns="http://www.w3.org/2000/svg"><rect width="10" height="10"/></svg>'
    urdf_ok = '<robot name="r"><link name="a"/></robot>'
    for fname, body in (("drawing.svg", svg_ok), ("bot.urdf", urdf_ok)):
        rf = tmp_path / f"r_{fname}"
        sf1 = tmp_path / f"s1_{fname}"
        sf2 = tmp_path / f"s2_{fname}"
        rf.write_bytes(body.encode("utf-8"))
        sf1.write_bytes(('<?xml version="1.0" encoding="utf_8_bom"?>' + body).encode("utf-8"))
        sf2.write_bytes(('<?xml version="1.0" encoding="Shift_JIS"?>' + body).encode("utf-8"))
        assert not compare_output_file(fname, rf, sf1, Path("cli"))[0]
        assert not compare_output_file(fname, rf, sf2, Path("cli"))[0]

    # 2) AUD-062 & AUD-063: Inherited stroke-opacity & stroke-width overrides preserved; redundant defaults elided
    s_ov = '<svg xmlns="http://www.w3.org/2000/svg"><g stroke="black" stroke-opacity="0"><path stroke-opacity="1" stroke-width="5" d="M0 0 L10 10"/></g></svg>'
    assert not compare_svg(s_ov, s_ov.replace(' stroke-opacity="1"', ""))[0]
    s_ln = '<svg xmlns="http://www.w3.org/2000/svg"><line x1="10" y1="30" x2="320" y2="30" fill="none" stroke="black"/></svg>'
    assert compare_svg(s_ln, s_ln.replace('stroke="black"', 'stroke="black" stroke-width="1"'))[0]
    s_parent_w = '<svg xmlns="http://www.w3.org/2000/svg"><g stroke-width="5"><line x1="10" y1="30" x2="320" y2="30" stroke="black" stroke-width="1"/></g></svg>'
    assert not compare_svg(s_parent_w, s_parent_w.replace(' stroke-width="1"', ""))[0]

    # 3) AUD-066 & AUD-068: Invalid px unit on stroke-miterlimit/offset rejected; simple <line> == <path M L>
    s_ml = '<svg xmlns="http://www.w3.org/2000/svg"><path stroke-miterlimit="20" d="M0 0 L10 10"/></svg>'
    assert not compare_svg(s_ml, s_ml.replace('20', '20px'))[0]
    s_path_eq = '<svg xmlns="http://www.w3.org/2000/svg"><path d="M10 30 L320 30" fill="none" stroke="black"/></svg>'
    assert compare_svg(s_ln, s_path_eq)[0]

    # 4) AUD-064: DXF SPLINE knot normalization (affine rescale matches; shifted interior knot rejected)
    def _spl(knots: list[float]) -> str:
        kstr = "".join(f"40\n{k}\n" for k in knots)
        return (
            "0\nSECTION\n2\nENTITIES\n0\nSPLINE\n8\n0\n70\n8\n71\n2\n72\n7\n73\n4\n74\n0\n"
            + kstr
            + "10\n0\n20\n0\n10\n0\n20\n200\n10\n200\n20\n200\n10\n200\n20\n0\n0\nENDSEC\n0\nEOF\n"
        )
    assert not compare_dxf(_spl([0, 0, 0, 0.001, 0.01, 0.01, 0.01]), _spl([0, 0, 0, 0.009, 0.01, 0.01, 0.01]))[0]
    assert compare_dxf(_spl([0, 0, 0, 0.5, 1.0, 1.0, 1.0]), _spl([0, 0, 0, 1.0, 2.0, 2.0, 2.0]))[0]

    # 5) AUD-067: DXF bipartite fallback reassigns greedy exact matches when global tolerance pairing exists
    def _two_circ(r1: float, r2: float) -> str:
        return (
            "0\nSECTION\n2\nENTITIES\n"
            f"0\nCIRCLE\n8\n0\n10\n0\n20\n0\n40\n{r1}\n"
            f"0\nCIRCLE\n8\n0\n10\n0\n20\n0\n40\n{r2}\n0\nENDSEC\n0\nEOF\n"
        )
    assert compare_dxf(_two_circ(10.0, 10.006), _two_circ(10.006, 10.012))[0]

    # 6) AUD-065: URDF tiny mesh scale collapse (0.0000254 -> 0) and joint travel removal (0.00008 -> 0) rejected
    u_tiny = (
        '<robot name="r"><link name="a"><visual><geometry>'
        '<mesh filename="m.stl" scale="0.0000254 0.0000254 0.0000254"/>'
        '</geometry></visual></link><link name="b"/>'
        '<joint name="j" type="prismatic"><parent link="a"/><child link="b"/>'
        '<limit lower="0" upper="0.00008" effort="10" velocity="1"/></joint></robot>'
    )
    assert compare_urdf(u_tiny, u_tiny)[0]
    assert not compare_urdf(u_tiny, u_tiny.replace("0.0000254", "0"))[0]
    assert not compare_urdf(u_tiny, u_tiny.replace("0.00008", "0"))[0]


def test_round25_audit_fixes(tmp_path: Path) -> None:
    # 1) AUD-062 & AUD-063: URDF lightweight mass zeroing (0.00008 -> 0) rejected; omitted joint <axis> defaults to (1,0,0)
    u_cap = (
        '<robot name="r"><link name="base"><inertial><mass value="0.00008"/>'
        '<inertia ixx="2e-10" ixy="0" ixz="0" iyy="2e-10" iyz="0" izz="2e-10"/></inertial></link>'
        '<link name="arm"/><joint name="slide" type="prismatic">'
        '<parent link="base"/><child link="arm"/><axis xyz="1 0 0"/>'
        '<limit lower="0" upper="0.1" effort="10" velocity="1"/></joint></robot>'
    )
    assert compare_urdf(u_cap, u_cap)[0]
    assert not compare_urdf(u_cap, u_cap.replace("0.00008", "0"))[0]
    assert compare_urdf(u_cap, u_cap.replace('<axis xyz="1 0 0"/>', ""))[0]
    assert not compare_urdf(u_cap, u_cap.replace('<axis xyz="1 0 0"/>', '<axis xyz="0 1 0"/>'))[0]

    # 2) AUD-064: SVG physical absolute unit conversions (210mm x 297mm == 21cm x 29.7cm; 1in == 25.4mm == 72pt);
    #    unitless user units remain distinct from physical mm.
    s_a4_mm = '<svg xmlns="http://www.w3.org/2000/svg" width="210mm" height="297mm" viewBox="0 0 210 297"><path stroke="black" d="M0 0 L210 297"/></svg>'
    s_a4_cm = s_a4_mm.replace("210mm", "21cm").replace("297mm", "29.7cm")
    s_a4_px = s_a4_mm.replace("210mm", "210").replace("297mm", "297")
    assert compare_svg(s_a4_mm, s_a4_cm)[0]
    assert not compare_svg(s_a4_mm, s_a4_px)[0]

    # 3) AUD-066: MCP stdio rejects non-JSON whitespace (vertical tab 0x0b) before JSON-RPC frame
    rpc_ok = '{"jsonrpc":"2.0","id":1,"result":{"ok":true}}\n'
    rpc_vt = "\x0b" + rpc_ok
    r_f, s_f = tmp_path / "r_rpc.txt", tmp_path / "s_vt.txt"
    r_f.write_bytes(rpc_ok.encode("utf-8"))
    s_f.write_bytes(rpc_vt.encode("utf-8"))
    assert not compare_output_file("stdout.txt", r_f, s_f, Path("cli"))[0]


def test_round26_audit_fixes(tmp_path: Path) -> None:
    from verifier.grade import _verify_urdf_mesh_sidecars

    # 1) AUD-061: Relative URDF mesh path "./part.stl" matches "part.stl" in both compare_urdf & _verify_urdf_mesh_sidecars
    u_rel = '<robot name="r"><link name="a"><visual><geometry><mesh filename="part.stl"/></geometry></visual></link></robot>'
    u_dot = u_rel.replace('filename="part.stl"', 'filename="./part.stl"')
    assert compare_urdf(u_rel, u_dot)[0]
    mesh_f = tmp_path / "part.stl"
    mesh_f.write_bytes(b"solid m\nendsolid m\n")
    urdf_f = tmp_path / "robot.urdf"
    urdf_f.write_text(u_dot, encoding="utf-8")
    assert _verify_urdf_mesh_sidecars({"robot.urdf": urdf_f, "part.stl": mesh_f})[0]
    assert _verify_urdf_mesh_sidecars({"sub/robot.urdf": urdf_f, "sub/part.stl": mesh_f})[0]
    urdf_esc = tmp_path / "esc.urdf"
    urdf_esc.write_text(u_rel.replace("part.stl", "../part.stl"), encoding="utf-8")
    assert not _verify_urdf_mesh_sidecars({"sub/robot.urdf": urdf_esc, "part.stl": mesh_f})[0]

    # 2) AUD-062: SVG inherited default stroke-linecap="butt", stroke-linejoin="miter", stroke-miterlimit="4", fill-rule="nonzero"
    s_base = '<svg xmlns="http://www.w3.org/2000/svg"><path fill="none" stroke="black" d="M10 10 L450 450 L10 450"/></svg>'
    assert compare_svg(s_base, s_base.replace("<path ", '<path stroke-linecap="butt" stroke-linejoin="miter" stroke-miterlimit="4" fill-rule="nonzero" '))[0]
    assert not compare_svg(s_base, s_base.replace("<path ", '<path stroke-linecap="round" '))[0]
    # Explicit override under non-default parent preserved!
    s_parent = '<svg xmlns="http://www.w3.org/2000/svg"><g stroke-linecap="round"><path fill="none" stroke="black" stroke-linecap="butt" d="M10 10 L450 450"/></g></svg>'
    assert not compare_svg(s_parent, s_parent.replace(' stroke-linecap="butt"', ""))[0]

    # 3) AUD-063: DXF TEXT default rotation (omitted group 50 == 0) rotates under INSERT (rot 0 vs 90 rejected)
    def _ins_text(rot: float, explicit_zero: bool = False) -> str:
        t50 = "50\n0\n" if explicit_zero else ""
        return (
            "0\nSECTION\n2\nBLOCKS\n0\nBLOCK\n2\nLBL\n10\n0\n20\n0\n"
            f"0\nTEXT\n8\n0\n10\n0\n20\n0\n40\n5\n{t50}1\nLABEL\n0\nENDBLK\n0\nENDSEC\n"
            f"0\nSECTION\n2\nENTITIES\n0\nINSERT\n8\n0\n2\nLBL\n10\n50\n20\n40\n50\n{rot}\n0\nENDSEC\n0\nEOF\n"
        )
    assert compare_dxf(_ins_text(0, False), _ins_text(0, True))[0]
    assert compare_dxf(_ins_text(90, False), _ins_text(90, True))[0]
    assert not compare_dxf(_ins_text(0, False), _ins_text(90, False))[0]

    # 4) Float values on count/total keys (e.g. {"params":{"count":2.5}}, {"total":12.75}) pass self-comparison;
    #    integer topology counts still enforce exact integer equality; planar 2D POLYLINE matches equivalent LWPOLYLINE.
    assert compare_json('{"params":{"count":2.5}}', '{"params":{"count":2.5}}')
    assert compare_json('{"result":{"total":12.75}}', '{"result":{"total":12.75}}')
    assert not compare_json('{"faces":6}', '{"faces":6.0001}')
    assert not compare_json('{"faces":6.0001}', '{"faces":6}')
    lw_rect = "0\nSECTION\n2\nENTITIES\n0\nLWPOLYLINE\n8\n0\n90\n4\n70\n1\n10\n0\n20\n0\n10\n100\n20\n0\n10\n100\n20\n50\n10\n0\n20\n50\n0\nENDSEC\n0\nEOF\n"
    pl_rect = (
        "0\nSECTION\n2\nENTITIES\n0\nPOLYLINE\n8\n0\n66\n1\n10\n0\n20\n0\n30\n0\n70\n1\n"
        "0\nVERTEX\n8\n0\n10\n0\n20\n0\n30\n0\n"
        "0\nVERTEX\n8\n0\n10\n100\n20\n0\n30\n0\n"
        "0\nVERTEX\n8\n0\n10\n100\n20\n50\n30\n0\n"
        "0\nVERTEX\n8\n0\n10\n0\n20\n50\n30\n0\n"
        "0\nSEQEND\n8\n0\n0\nENDSEC\n0\nEOF\n"
    )
    assert compare_dxf(lw_rect, pl_rect)[0]


def test_round28_audit_fixes(tmp_path: Path) -> None:
    # 1) AUD-061: Undirected static SVG segments match reversed endpoints; closed rectangular path matches cyclic shift;
    #    dashed or marker-bearing paths preserve direction!
    s_seg = '<svg xmlns="http://www.w3.org/2000/svg" width="500" height="500"><path fill="none" stroke="black" d="M10 10 L210 10"/></svg>'
    assert compare_svg(s_seg, s_seg.replace("M10 10 L210 10", "M210 10 L10 10"))[0]
    s_dashed = s_seg.replace('stroke="black"', 'stroke="black" stroke-dasharray="10,4"')
    assert not compare_svg(s_dashed, s_dashed.replace("M10 10 L210 10", "M210 10 L10 10"))[0]
    s_box1 = '<svg xmlns="http://www.w3.org/2000/svg"><path fill="none" stroke="black" d="M0 0 L100 0 L100 50 L0 50 Z"/></svg>'
    s_box2 = '<svg xmlns="http://www.w3.org/2000/svg"><path fill="none" stroke="black" d="M100 0 L100 50 L0 50 L0 0 Z"/></svg>'
    assert compare_svg(s_box1, s_box2)[0]

    # 2) AUD-062: URDF origin rpy compared as SO(3) rotation (0 0 0 == 0 0 2pi == pi pi pi; 0 0 0.1 rejected)
    u_j = (
        '<robot name="r"><link name="base"/><link name="arm"/>'
        '<joint name="j" type="continuous"><origin xyz="0 0 0" rpy="0 0 0"/>'
        '<parent link="base"/><child link="arm"/></joint></robot>'
    )
    assert compare_urdf(u_j, u_j.replace('rpy="0 0 0"', 'rpy="0 0 6.283185307179586"'))[0]
    assert compare_urdf(u_j, u_j.replace('rpy="0 0 0"', 'rpy="3.141592653589793 3.141592653589793 3.141592653589793"'))[0]
    assert not compare_urdf(u_j, u_j.replace('rpy="0 0 0"', 'rpy="0 0 0.1"'))[0]


def test_round29_audit_fixes(tmp_path: Path) -> None:
    # 1) AUD-061: Inherited SVG marker-end preserves path direction (reversing leader arrow rejected)
    s_arrow = (
        '<svg xmlns="http://www.w3.org/2000/svg">'
        '<defs><marker id="arrow" orient="auto"><path d="M0 0 L10 5 L0 10 Z"/></marker></defs>'
        '<g marker-end="url(#arrow)"><path fill="none" stroke="black" d="M50 50 L450 450"/></g></svg>'
    )
    assert compare_svg(s_arrow, s_arrow)[0]
    assert not compare_svg(s_arrow, s_arrow.replace("M50 50 L450 450", "M450 450 L50 50"))[0]

    # 2) AUD-062: Equivalent CSV quote-all CRLF matches unquoted LF; whitespace/value differences rejected
    c_plain = tmp_path / "plain.csv"
    c_quoted = tmp_path / "quoted.csv"
    c_diff = tmp_path / "diff.csv"
    c_plain.write_bytes(b"Part,Quantity,Material\nPlate,2,Steel\n")
    c_quoted.write_bytes(b'"Part","Quantity","Material"\r\n"Plate","2","Steel"\r\n')
    c_diff.write_bytes(b'"Part","Quantity","Material"\r\n"Plate ","2","Steel"\r\n')
    assert compare_output_file("bom.csv", c_plain, c_quoted, Path("cli"))[0]
    assert not compare_output_file("bom.csv", c_plain, c_diff, Path("cli"))[0]

    # 3) AUD-064: DXF nonuniformly scaled CIRCLE preserves extrusion thickness (group 39)
    def _thick_circ(th: float) -> str:
        return (
            "0\nSECTION\n2\nBLOCKS\n0\nBLOCK\n2\nC\n10\n0\n20\n0\n"
            f"0\nCIRCLE\n8\n0\n10\n0\n20\n0\n40\n10\n39\n{th}\n0\nENDBLK\n0\nENDSEC\n"
            "0\nSECTION\n2\nENTITIES\n0\nINSERT\n8\n0\n2\nC\n10\n0\n20\n0\n41\n1\n42\n2\n0\nENDSEC\n0\nEOF\n"
        )
    assert compare_dxf(_thick_circ(5.0), _thick_circ(5.0))[0]
    assert not compare_dxf(_thick_circ(5.0), _thick_circ(0.0))[0]


def test_round30_audit_fixes(tmp_path: Path) -> None:
    # 1) AUD-061: Tilted 3D DXF INSERT (normal=(0,1,0)) preserves nonuniform ellipse minor radius (0.1 vs 0.9 rejected)
    def _tilted_circ(sy: float) -> str:
        return (
            "0\nSECTION\n2\nBLOCKS\n0\nBLOCK\n2\nC\n10\n0\n20\n0\n"
            "0\nCIRCLE\n8\n0\n10\n0\n20\n0\n40\n100\n0\nENDBLK\n0\nENDSEC\n"
            f"0\nSECTION\n2\nENTITIES\n0\nINSERT\n8\n0\n2\nC\n10\n0\n20\n0\n41\n1\n42\n{sy}\n210\n0\n220\n1\n230\n0\n0\nENDSEC\n0\nEOF\n"
        )
    assert compare_dxf(_tilted_circ(0.9), _tilted_circ(0.9))[0]
    assert not compare_dxf(_tilted_circ(0.1), _tilted_circ(0.9))[0]

    # 2) AUD-062: Moving DXF INSERT from model space (67=0) to paper space (67=1) rejected
    def _ins_space(sp67: int) -> str:
        return (
            "0\nSECTION\n2\nBLOCKS\n0\nBLOCK\n2\nL\n10\n0\n20\n0\n"
            "0\nLINE\n8\n0\n10\n0\n20\n0\n11\n200\n21\n0\n0\nENDBLK\n0\nENDSEC\n"
            f"0\nSECTION\n2\nENTITIES\n0\nINSERT\n8\n0\n67\n{sp67}\n2\nL\n10\n0\n20\n0\n0\nENDSEC\n0\nEOF\n"
        )
    assert compare_dxf(_ins_space(0), _ins_space(0))[0]
    assert not compare_dxf(_ins_space(0), _ins_space(1))[0]

    # 3) AUD-063: DXF BYBLOCK linetype resolves parent INSERT linetype (DASHED vs CONTINUOUS rejected)
    def _ins_byblock_lt(plt: str) -> str:
        return (
            "0\nSECTION\n2\nTABLES\n0\nTABLE\n2\nLTYPE\n"
            "0\nLTYPE\n2\nDASHED\n70\n0\n3\nDashed\n72\n65\n73\n2\n40\n10\n49\n5\n49\n-5\n"
            "0\nENDTAB\n0\nENDSEC\n"
            "0\nSECTION\n2\nBLOCKS\n0\nBLOCK\n2\nL\n10\n0\n20\n0\n"
            "0\nLINE\n8\n0\n6\nBYBLOCK\n10\n0\n20\n0\n11\n200\n21\n0\n0\nENDBLK\n0\nENDSEC\n"
            f"0\nSECTION\n2\nENTITIES\n0\nINSERT\n8\n0\n6\n{plt}\n2\nL\n10\n0\n20\n0\n0\nENDSEC\n0\nEOF\n"
        )
    assert compare_dxf(_ins_byblock_lt("DASHED"), _ins_byblock_lt("DASHED"))[0]
    assert not compare_dxf(_ins_byblock_lt("DASHED"), _ins_byblock_lt("CONTINUOUS"))[0]

    # 4) AUD-064: glTF strict integer layout fields, componentType enum, and bufferView bounds
    gltf_ok = {
        "asset": {"version": "2.0"},
        "buffers": [{"byteLength": 36000}],
        "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": 36000}],
        "accessors": [{"bufferView": 0, "componentType": 5126, "count": 3000, "type": "VEC3"}],
    }
    gr, gs_short, gs_ctype = tmp_path / "r.gltf", tmp_path / "short.gltf", tmp_path / "ctype.gltf"
    gr.write_text(json.dumps(gltf_ok), encoding="utf-8")
    g_short = json.loads(json.dumps(gltf_ok))
    g_short["bufferViews"][0]["byteLength"] = 35999
    gs_short.write_text(json.dumps(g_short), encoding="utf-8")
    g_ct = json.loads(json.dumps(gltf_ok))
    g_ct["accessors"][0]["componentType"] = 5126.5
    gs_ctype.write_text(json.dumps(g_ct), encoding="utf-8")
    assert compare_output_file("out.gltf", gr, gr, Path("cli"))[0]
    assert not compare_output_file("out.gltf", gr, gs_short, Path("cli"))[0]
    assert not compare_output_file("out.gltf", gr, gs_ctype, Path("cli"))[0]

    # 5) AUD-065 & AUD-066: SVG default fill="black" matches omitted fill (while red/none/parent override rejected);
    #    stroke-dasharray="20" == "20 20" and "20 10" == "20 10 20 10" (while "20 12" & "10 20" rejected)
    s_fill = '<svg xmlns="http://www.w3.org/2000/svg"><path d="M100 100 H500 V300 H100 Z"/></svg>'
    assert compare_svg(s_fill, s_fill.replace("<path ", '<path fill="black" '))[0]
    assert not compare_svg(s_fill, s_fill.replace("<path ", '<path fill="red" '))[0]
    assert not compare_svg(s_fill, s_fill.replace("<path ", '<path fill="none" '))[0]
    s_parent_fill = '<svg xmlns="http://www.w3.org/2000/svg"><g fill="red"><path fill="black" d="M100 100 H500 V300 H100 Z"/></g></svg>'
    assert not compare_svg(s_parent_fill, s_parent_fill.replace(' fill="black"', ""))[0]

    s_dash = '<svg xmlns="http://www.w3.org/2000/svg"><path fill="none" stroke="black" stroke-dasharray="20" d="M0 0 L600 0"/></svg>'
    assert compare_svg(s_dash, s_dash.replace('"20"', '"20 20"'))[0]
    assert compare_svg(s_dash.replace('"20"', '"20 10"'), s_dash.replace('"20"', '"20 10 20 10"'))[0]
    assert not compare_svg(s_dash.replace('"20"', '"20 10"'), s_dash.replace('"20"', '"20 12"'))[0]
    assert not compare_svg(s_dash.replace('"20"', '"20 10"'), s_dash.replace('"20"', '"10 20"'))[0]


def test_round31_audit_fixes(tmp_path: Path) -> None:
    # 1) AUD-062: Inert anonymous <g> wrapper flattened in static SVG; styled/transformed/identified <g> preserved
    p = '<path fill="none" stroke="black" d="M20 20 L120 20 L120 120 L20 120 Z"/>'
    s_plain = f'<svg xmlns="http://www.w3.org/2000/svg" width="500" height="500">{p}</svg>'
    s_grp = f'<svg xmlns="http://www.w3.org/2000/svg" width="500" height="500"><g>{p}</g></svg>'
    s_op = f'<svg xmlns="http://www.w3.org/2000/svg" width="500" height="500"><g opacity="0.5">{p}</g></svg>'
    assert compare_svg(s_plain, s_grp)[0]
    assert not compare_svg(s_plain, s_op)[0]

    # 2) AUD-063: CSV export byte report normalizes byte length across quote-all vs minimal quoting
    assert compare_json(
        json.dumps({"path": "/tmp/bom.csv", "bytes": 40}),
        json.dumps({"path": "/tmp/bom.csv", "bytes": 54}),
    )


def test_round32_audit_fixes(tmp_path: Path) -> None:
    # 1) AUD-062: DXF group 440 transparency (alpha 0 = 33554432 rejected against opaque; opaque 0x020000FF matches omitted)
    def _tr_line(extra: str) -> str:
        return (
            "0\nSECTION\n2\nHEADER\n9\n$ACADVER\n1\nAC1027\n0\nENDSEC\n"
            f"0\nSECTION\n2\nENTITIES\n0\nLINE\n5\n10\n100\nAcDbEntity\n8\n0\n{extra}100\nAcDbLine\n10\n0\n20\n0\n11\n100\n21\n100\n0\nENDSEC\n0\nEOF\n"
        )
    assert compare_dxf(_tr_line(""), _tr_line("440\n33554687\n"))[0]  # 0x020000FF == opaque
    assert not compare_dxf(_tr_line(""), _tr_line("440\n33554432\n"))[0]  # 0x02000000 == alpha 0

    # 2) AUD-063: DXF TEXT explicit standard defaults (41=1, 51=0, 71=0, 72=0, 73=0, 7=STANDARD) match omitted
    t_base = "0\nSECTION\n2\nENTITIES\n0\nTEXT\n8\n0\n10\n10\n20\n20\n40\n3\n1\nLENGTH\n0\nENDSEC\n0\nEOF\n"
    for pair in ("41\n1\n", "51\n0\n", "71\n0\n", "72\n0\n", "73\n0\n", "7\nSTANDARD\n"):
        assert compare_dxf(t_base, t_base.replace("1\nLENGTH\n", f"1\nLENGTH\n{pair}"))[0]
    assert not compare_dxf(t_base, t_base.replace("1\nLENGTH\n", "1\nLENGTH\n41\n2\n"))[0]
    assert not compare_dxf(t_base, t_base.replace("1\nLENGTH\n", "1\nLENGTH\n7\nBOLD\n"))[0]

    # 3) AUD-064: URDF zero-thickness box (0.0001 -> 0) and zero-radius cylinder rejected
    u_shim = '<robot name="r"><link name="s"><visual><geometry><box size="0.035 0.02 0.0001"/></geometry></visual></link></robot>'
    assert compare_urdf(u_shim, u_shim)[0]
    assert not compare_urdf(u_shim, u_shim.replace("0.0001", "0"))[0]
    u_cyl = '<robot name="r"><link name="c"><visual><geometry><cylinder radius="0.0001" length="0.05"/></geometry></visual></link></robot>'
    assert not compare_urdf(u_cyl, u_cyl.replace("0.0001", "0"))[0]

    # 4) AUD-065 & AUD-066: glTF malformed list type does not raise; default mode=4/byteOffset=0 & sparse accessors pass
    gltf_tri = {
        "asset": {"version": "2.0"},
        "buffers": [{"byteLength": 64}],
        "bufferViews": [{"buffer": 0, "byteLength": 36}, {"buffer": 0, "byteOffset": 36, "byteLength": 16}],
        "accessors": [{"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
    }
    gr = tmp_path / "tri.gltf"
    gr.write_text(json.dumps(gltf_tri), encoding="utf-8")
    g_def = json.loads(json.dumps(gltf_tri))
    g_def["bufferViews"][0]["byteOffset"] = 0
    g_def["meshes"][0]["primitives"][0]["mode"] = 4
    gd = tmp_path / "tri_def.gltf"
    gd.write_text(json.dumps(g_def), encoding="utf-8")
    assert compare_output_file("part.gltf", gr, gd, Path("cli"))[0]

    g_bad = json.loads(json.dumps(gltf_tri))
    g_bad["accessors"][0]["type"] = ["VEC3"]
    gb = tmp_path / "tri_bad.gltf"
    gb.write_text(json.dumps(g_bad), encoding="utf-8")
    assert not compare_output_file("part.gltf", gr, gb, Path("cli"))[0]

    g_sp = json.loads(json.dumps(gltf_tri))
    g_sp["accessors"][0]["sparse"] = {
        "count": 1,
        "indices": {"bufferView": 1, "byteOffset": 0, "componentType": 5123},
        "values": {"bufferView": 1, "byteOffset": 4},
    }
    gsp = tmp_path / "tri_sparse.gltf"
    gsp.write_text(json.dumps(g_sp), encoding="utf-8")
    assert compare_output_file("x.gltf", gsp, gsp, Path("cli"))[0]

    # 5) AUD-067: Structured JSON saved to stats.txt or suffixless file uses JSON comparison semantics
    sr, ss = tmp_path / "r_stats.txt", tmp_path / "s_stats.txt"
    sr.write_text('{"a": 1, "b": 2}\n', encoding="utf-8")
    ss.write_text('{"b": 2, "a": 1}\n', encoding="utf-8")
    assert compare_output_file("stats.txt", sr, ss, Path("cli"))[0]
    assert compare_output_file("result", sr, ss, Path("cli"))[0]


def test_round33_audit_fixes(tmp_path: Path) -> None:
    # 1) AUD-061: Omitted zero-valued SVG shape coordinates match explicit cx="0"/cy="0"/x="0"/y="0"
    s_shapes = '<svg xmlns="http://www.w3.org/2000/svg"><g transform="translate(50 50)"><circle cx="0" cy="0" r="50"/><rect x="0" y="0" width="80" height="60"/></g></svg>'
    assert compare_svg(s_shapes, s_shapes.replace(' cx="0" cy="0"', ""))[0]
    assert compare_svg(s_shapes, s_shapes.replace(' x="0" y="0"', ""))[0]
    assert not compare_svg(s_shapes, s_shapes.replace('cx="0"', 'cx="5"'))[0]

    # 2) AUD-062: SVG opacity fractions and percentages match (0.5 == 50%)
    s_op = '<svg xmlns="http://www.w3.org/2000/svg"><path opacity="0.5" stroke="black" stroke-opacity="0.5" d="M0 0 L10 10"/></svg>'
    assert compare_svg(s_op, s_op.replace("0.5", "50%"))[0]

    # 3) AUD-063: SVG xml:space="preserve" preserves spacing & <tspan> separator spacing preserved
    s_pres = '<svg xmlns="http://www.w3.org/2000/svg"><text xml:space="preserve" font-size="32">M12          25 Nm</text></svg>'
    assert not compare_svg(s_pres, s_pres.replace("          ", " "))[0]
    s_tspan = '<svg xmlns="http://www.w3.org/2000/svg"><text>12<tspan> mm</tspan></text></svg>'
    assert not compare_svg(s_tspan, s_tspan.replace("<tspan> mm", "<tspan>mm"))[0]

    # 4) AUD-064: Malformed concatenated SVG dasharray ("10px5px") rejected; valid "10px 5px" / "10px,5px" accepted
    s_da = '<svg xmlns="http://www.w3.org/2000/svg"><path stroke="black" stroke-dasharray="10 5" d="M0 0 L100 0"/></svg>'
    assert compare_svg(s_da, s_da.replace("10 5", "10px 5px"))[0]
    assert compare_svg(s_da, s_da.replace("10 5", "10px,5px"))[0]
    assert not compare_svg(s_da, s_da.replace("10 5", "10px5px"))[0]

    # 5) AUD-065 & AUD-066: DXF ByBlock lineweight (370=-2) & INSERT anisotropic TEXT width factor scaling
    def _ins_lw(lw: int) -> str:
        return (
            "0\nSECTION\n2\nBLOCKS\n0\nBLOCK\n2\nB\n10\n0\n20\n0\n"
            "0\nLINE\n8\n0\n370\n-2\n10\n0\n20\n0\n11\n100\n21\n0\n0\nENDBLK\n0\nENDSEC\n"
            f"0\nSECTION\n2\nENTITIES\n0\nINSERT\n8\n0\n370\n{lw}\n2\nB\n10\n0\n20\n0\n0\nENDSEC\n0\nEOF\n"
        )
    assert compare_dxf(_ins_lw(211), _ins_lw(211))[0]
    assert not compare_dxf(_ins_lw(211), _ins_lw(5))[0]

    def _ins_txt_sx(sx: float) -> str:
        return (
            "0\nSECTION\n2\nBLOCKS\n0\nBLOCK\n2\nT\n10\n0\n20\n0\n"
            "0\nTEXT\n8\n0\n10\n0\n20\n0\n40\n5\n1\nM12\n0\nENDBLK\n0\nENDSEC\n"
            f"0\nSECTION\n2\nENTITIES\n0\nINSERT\n8\n0\n2\nT\n10\n20\n20\n15\n41\n{sx}\n42\n1\n0\nENDSEC\n0\nEOF\n"
        )
    assert compare_dxf(_ins_txt_sx(1), _ins_txt_sx(1))[0]
    assert not compare_dxf(_ins_txt_sx(1), _ins_txt_sx(10))[0]

    # 6) AUD-067 & AUD-069: glTF fractional scene/children indices rejected; suffixless SVG sniffed & compared semantically
    gltf_sc = {"asset": {"version": "2.0"}, "scenes": [{"nodes": [0]}], "nodes": [{"children": [1]}, {}]}
    gr, gs1, gs2 = tmp_path / "sc_r.gltf", tmp_path / "sc_s1.gltf", tmp_path / "sc_s2.gltf"
    gr.write_text(json.dumps(gltf_sc), encoding="utf-8")
    g1 = json.loads(json.dumps(gltf_sc))
    g1["scenes"][0]["nodes"] = [0.000001]
    gs1.write_text(json.dumps(g1), encoding="utf-8")
    g2 = json.loads(json.dumps(gltf_sc))
    g2["nodes"][0]["children"] = [1.00001]
    gs2.write_text(json.dumps(g2), encoding="utf-8")
    assert compare_output_file("assembly.gltf", gr, gr, Path("cli"))[0]
    assert not compare_output_file("assembly.gltf", gr, gs1, Path("cli"))[0]
    assert not compare_output_file("assembly.gltf", gr, gs2, Path("cli"))[0]

    sr, spx = tmp_path / "drw_r", tmp_path / "drw_px"
    sr.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="500" height="500"><path stroke="black" d="M0 0 L10 10"/></svg>', encoding="utf-8")
    spx.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="500px" height="500px"><path stroke="black" d="M0 0 L10 10"/></svg>', encoding="utf-8")
    assert compare_output_file("drawing", sr, spx, Path("cli"))[0]


def test_round34_audit_fixes(tmp_path: Path) -> None:
    # 1) AUD-062: Shared inheritable stroke on parent <g> matches per-path stroke; opacity/transform <g> still preserved
    s_per_path = '<svg xmlns="http://www.w3.org/2000/svg"><g><path fill="none" stroke="black" d="M0 0 L10 10"/><path fill="none" stroke="black" d="M20 0 L30 10"/></g></svg>'
    s_grp_prop = '<svg xmlns="http://www.w3.org/2000/svg"><g stroke="black"><path fill="none" d="M0 0 L10 10"/><path fill="none" d="M20 0 L30 10"/></g></svg>'
    s_grp_red = '<svg xmlns="http://www.w3.org/2000/svg"><g stroke="red"><path fill="none" d="M0 0 L10 10"/><path fill="none" d="M20 0 L30 10"/></g></svg>'
    assert compare_svg(s_per_path, s_grp_prop)[0]
    assert not compare_svg(s_per_path, s_grp_red)[0]

    # 2) AUD-063: Static unrounded <rect> canonicalizes to equivalent closed <path>; rounded rect stays distinct
    s_rect = '<svg xmlns="http://www.w3.org/2000/svg" width="500" height="500"><rect x="20" y="20" width="300" height="300" fill="none" stroke="black"/></svg>'
    s_path = '<svg xmlns="http://www.w3.org/2000/svg" width="500" height="500"><path d="M20 20H320V320H20Z" fill="none" stroke="black"/></svg>'
    s_rnd = '<svg xmlns="http://www.w3.org/2000/svg" width="500" height="500"><rect x="20" y="20" width="300" height="300" rx="5" fill="none" stroke="black"/></svg>'
    assert compare_svg(s_rect, s_path)[0]
    assert not compare_svg(s_rect, s_rnd)[0]

    # 3) AUD-064: Extensionless DXF sniffed and compared semantically
    d1 = tmp_path / "flat_a"
    d2 = tmp_path / "flat_b"
    d1.write_text("0\nSECTION\n2\nENTITIES\n0\nLINE\n8\n0\n10\n0\n20\n0\n11\n100\n21\n0\n0\nENDSEC\n0\nEOF\n", encoding="utf-8")
    d2.write_text("0\nSECTION\n2\nENTITIES\n0\nLINE\n8\n0\n10\n100\n20\n0\n11\n0\n21\n0\n0\nENDSEC\n0\nEOF\n", encoding="utf-8")
    assert compare_output_file("flat", d1, d2, Path("cli"))[0]

    # 4) AUD-066: Literal "<ID_0>" placeholder cannot forge a real normalized 13-char base36 ID
    assert not compare_json(
        json.dumps({"sheet": "3vdmdzvp8v0v0"}),
        json.dumps({"sheet": "<ID_0>"}),
    )


def test_round35_audit_fixes(tmp_path: Path) -> None:
    # 1) AUD-061: DXF DIMENSION resolves *D1 graphics block (wrong text 500mm & missing block rejected; *D1 -> *D99 accepted)
    dim_dxf = (
        "0\nSECTION\n2\nBLOCKS\n0\nBLOCK\n2\n*D1\n10\n0\n20\n0\n"
        "0\nLINE\n8\n0\n10\n0\n20\n0\n11\n100\n21\n0\n"
        "0\nTEXT\n8\n0\n10\n50\n20\n5\n40\n3\n1\n100mm\n0\nENDBLK\n0\nENDSEC\n"
        "0\nSECTION\n2\nENTITIES\n0\nDIMENSION\n8\n0\n2\n*D1\n10\n100\n20\n10\n11\n50\n21\n10\n0\nENDSEC\n0\nEOF\n"
    )
    assert compare_dxf(dim_dxf, dim_dxf.replace("*D1", "*D99"))[0]
    assert not compare_dxf(dim_dxf, dim_dxf.replace("100mm", "500mm"))[0]
    assert not compare_dxf(dim_dxf, dim_dxf[dim_dxf.index("0\nSECTION\n2\nENTITIES"):])[0]

    # 2) AUD-062: SVG <polygon> matches closed straight <path>; <polyline> matches open straight <path> & differs from <polygon>
    s_poly = '<svg xmlns="http://www.w3.org/2000/svg"><g stroke="black" fill="none"><polygon points="10,10 80,10 80,50 10,50"/></g></svg>'
    s_path_c = '<svg xmlns="http://www.w3.org/2000/svg"><g stroke="black" fill="none"><path d="M10 10 L80 10 L80 50 L10 50 Z"/></g></svg>'
    s_pline = '<svg xmlns="http://www.w3.org/2000/svg"><g stroke="black" fill="none"><polyline points="10,10 80,10 80,50 10,50"/></g></svg>'
    s_path_o = '<svg xmlns="http://www.w3.org/2000/svg"><g stroke="black" fill="none"><path d="M10 10 L80 10 L80 50 L10 50"/></g></svg>'
    assert compare_svg(s_poly, s_path_c)[0]
    assert compare_svg(s_pline, s_path_o)[0]
    assert not compare_svg(s_poly, s_pline)[0]

    # 3) AUD-063 & AUD-064: DXF referenced STYLE table compared; glTF explicit identity node transforms match omitted
    st_dxf = (
        "0\nSECTION\n2\nTABLES\n0\nTABLE\n2\nSTYLE\n0\nSTYLE\n2\nNOTES\n70\n0\n40\n0\n41\n1\n50\n0\n71\n0\n3\ntxt.shx\n0\nENDTAB\n0\nENDSEC\n"
        "0\nSECTION\n2\nENTITIES\n0\nTEXT\n8\n0\n7\nNOTES\n10\n0\n20\n0\n40\n5\n1\nHI\n0\nENDSEC\n0\nEOF\n"
    )
    assert compare_dxf(st_dxf, st_dxf)[0]
    assert not compare_dxf(st_dxf, st_dxf.replace("txt.shx", "arial.ttf"))[0]

    g_base = tmp_path / "id_base.gltf"
    g_expl = tmp_path / "id_expl.gltf"
    g_base.write_text(json.dumps({"asset": {"version": "2.0"}, "nodes": [{"name": "root"}]}), encoding="utf-8")
    g_expl.write_text(json.dumps({"asset": {"version": "2.0"}, "nodes": [{"name": "root", "translation": [0, 0, 0], "rotation": [0, 0, 0, 1], "scale": [1, 1, 1]}]}), encoding="utf-8")
    assert compare_output_file("m.gltf", g_base, g_expl, Path("cli"))[0]


def test_round36_audit_fixes(tmp_path: Path) -> None:
    # 1) AUD-061: Static SVG path local similarity transforms (translate, uniform scale + stroke-width, <g transform>)
    svg_ref = '<svg xmlns="http://www.w3.org/2000/svg" width="500" height="500"><path d="M10 10 L100 100 L150 200" fill="none" stroke="black" stroke-width="1"/></svg>'
    svg_tr = '<svg xmlns="http://www.w3.org/2000/svg" width="500" height="500"><path d="M0 0 L90 90 L140 190" fill="none" stroke="black" stroke-width="1" transform="translate(10,10)"/></svg>'
    svg_sc = '<svg xmlns="http://www.w3.org/2000/svg" width="500" height="500"><path d="M20 20 L200 200 L300 400" fill="none" stroke="black" stroke-width="2" transform="scale(0.5)"/></svg>'
    svg_g = '<svg xmlns="http://www.w3.org/2000/svg" width="500" height="500"><g transform="translate(10,10)"><path d="M0 0 L90 90 L140 190" fill="none" stroke="black" stroke-width="1"/></g></svg>'
    svg_bad_pt = '<svg xmlns="http://www.w3.org/2000/svg" width="500" height="500"><path d="M0 0 L90 90 L141 190" fill="none" stroke="black" stroke-width="1" transform="translate(10,10)"/></svg>'
    svg_bad_sw = '<svg xmlns="http://www.w3.org/2000/svg" width="500" height="500"><path d="M20 20 L200 200 L300 400" fill="none" stroke="black" stroke-width="1" transform="scale(0.5)"/></svg>'
    assert compare_svg(svg_ref, svg_tr)[0]
    assert compare_svg(svg_ref, svg_sc)[0]
    assert compare_svg(svg_ref, svg_g)[0]
    assert not compare_svg(svg_ref, svg_bad_pt)[0]
    assert not compare_svg(svg_ref, svg_bad_sw)[0]

    # 2) AUD-062: SVG explicit "inherit" on inherited presentation attrs (stroke-width="inherit", root initial value; invalid literal rejected)
    svg_inh_ref = '<svg xmlns="http://www.w3.org/2000/svg"><g stroke-width="3"><path stroke="black" d="M0 0 L10 10"/></g></svg>'
    svg_inh_sub = '<svg xmlns="http://www.w3.org/2000/svg"><g stroke-width="3"><path stroke="black" stroke-width="inherit" d="M0 0 L10 10"/></g></svg>'
    svg_inh_root = '<svg xmlns="http://www.w3.org/2000/svg" stroke-width="inherit"><path stroke="black" d="M0 0 L10 10"/></svg>'
    svg_def_root = '<svg xmlns="http://www.w3.org/2000/svg"><path stroke="black" d="M0 0 L10 10"/></svg>'
    svg_bad_len = '<svg xmlns="http://www.w3.org/2000/svg"><g stroke-width="3"><path stroke="black" stroke-width="bogus" d="M0 0 L10 10"/></g></svg>'
    assert compare_svg(svg_inh_sub, svg_inh_sub)[0]
    assert compare_svg(svg_inh_ref, svg_inh_sub)[0]
    assert compare_svg(svg_def_root, svg_inh_root)[0]
    assert not compare_svg(svg_inh_ref, svg_bad_len)[0]

    # 3) AUD-063: URDF robot-level named material references match inline definitions; color change, undefined, or conflicting rejected
    urdf_inline = '<robot name="r"><link name="a"><visual><geometry><box size="1 2 3"/></geometry><material name="blue"><color rgba="0 0 1 1"/></material></visual></link></robot>'
    urdf_ref = '<robot name="r"><material name="blue"><color rgba="0 0 1 1"/></material><link name="a"><visual><geometry><box size="1 2 3"/></geometry><material name="blue"/></visual></link></robot>'
    urdf_red = '<robot name="r"><material name="blue"><color rgba="1 0 0 1"/></material><link name="a"><visual><geometry><box size="1 2 3"/></geometry><material name="blue"/></visual></link></robot>'
    urdf_undef = '<robot name="r"><link name="a"><visual><geometry><box size="1 2 3"/></geometry><material name="missing"/></visual></link></robot>'
    urdf_conflict = '<robot name="r"><material name="blue"><color rgba="0 0 1 1"/></material><link name="a"><visual><geometry><box size="1 2 3"/></geometry><material name="blue"><color rgba="1 0 0 1"/></material></visual></link></robot>'
    assert compare_urdf(urdf_inline, urdf_ref)[0]
    assert not compare_urdf(urdf_inline, urdf_red)[0]
    assert not compare_urdf(urdf_inline, urdf_undef)[0]
    assert not compare_urdf(urdf_inline, urdf_conflict)[0]

    # 4) AUD-064: glTF static node quaternion sign equivalence (q == -q), rejecting inverse rotation and non-unit quaternions
    v = 2.0 ** -0.5
    gq_pos = tmp_path / "q_pos.gltf"
    gq_neg = tmp_path / "q_neg.gltf"
    gq_inv = tmp_path / "q_inv.gltf"
    gq_nonunit = tmp_path / "q_nonunit.gltf"
    gq_pos.write_text(json.dumps({"asset": {"version": "2.0"}, "nodes": [{"name": "n", "rotation": [0, 0, v, v]}]}), encoding="utf-8")
    gq_neg.write_text(json.dumps({"asset": {"version": "2.0"}, "nodes": [{"name": "n", "rotation": [0, 0, -v, -v]}]}), encoding="utf-8")
    gq_inv.write_text(json.dumps({"asset": {"version": "2.0"}, "nodes": [{"name": "n", "rotation": [0, 0, -v, v]}]}), encoding="utf-8")
    gq_nonunit.write_text(json.dumps({"asset": {"version": "2.0"}, "nodes": [{"name": "n", "rotation": [0, 0, 2.0, 0.0]}]}), encoding="utf-8")
    assert compare_output_file("part.gltf", gq_pos, gq_neg, Path("cli"))[0]
    assert not compare_output_file("part.gltf", gq_pos, gq_inv, Path("cli"))[0]
    assert not compare_output_file("part.gltf", gq_pos, gq_nonunit, Path("cli"))[0]


def test_round37_audit_fixes(tmp_path: Path) -> None:
    # 1) AUD-061: Slender URDF shaft rejects negative or zero principal moment even when transverse moments are 2000x larger
    shaft_ref = (
        '<robot name="r"><link name="s"><inertial>'
        '<mass value="0.1"/>'
        '<inertia ixx="0.000005" ixy="0" ixz="0" iyy="0.01" iyz="0" izz="0.01"/>'
        '</inertial></link></robot>'
    )
    assert compare_urdf(shaft_ref, shaft_ref)[0]
    assert compare_urdf(shaft_ref, shaft_ref.replace('ixy="0"', 'ixy="1e-16"'))[0]
    assert not compare_urdf(shaft_ref, shaft_ref.replace("0.000005", "-0.000004"))[0]
    assert not compare_urdf(shaft_ref, shaft_ref.replace("0.000005", "0"))[0]

    # 2) AUD-062: Cancelling nested DXF INSERT scales (1,0.5) * (1,2) normalize back to CIRCLE matching identity & flattened CIRCLE
    def _nested_circle(sy_in: float, sy_out: float) -> str:
        return (
            "0\nSECTION\n2\nBLOCKS\n"
            "0\nBLOCK\n2\nB1\n10\n0\n20\n0\n"
            "0\nCIRCLE\n8\n0\n10\n0\n20\n0\n40\n100\n0\nENDBLK\n"
            "0\nBLOCK\n2\nB2\n10\n0\n20\n0\n"
            f"0\nINSERT\n8\n0\n2\nB1\n10\n0\n20\n0\n41\n1\n42\n{sy_in}\n0\nENDBLK\n"
            "0\nENDSEC\n"
            "0\nSECTION\n2\nENTITIES\n"
            f"0\nINSERT\n8\n0\n2\nB2\n10\n0\n20\n0\n41\n1\n42\n{sy_out}\n"
            "0\nENDSEC\n0\nEOF\n"
        )

    flat_circle = "0\nSECTION\n2\nENTITIES\n0\nCIRCLE\n8\n0\n10\n0\n20\n0\n40\n100\n0\nENDSEC\n0\nEOF\n"
    assert compare_dxf(_nested_circle(1.0, 1.0), _nested_circle(0.5, 2.0))[0]
    assert compare_dxf(flat_circle, _nested_circle(0.5, 2.0))[0]
    assert not compare_dxf(flat_circle, _nested_circle(0.5, 1.0))[0]

    # 3) AUD-063: Reversed undirected single SVG closed polygon matches; dashed/marker paths still enforce winding direction
    s_cw = '<svg xmlns="http://www.w3.org/2000/svg"><path d="M20 20 L420 20 L420 420 Z" fill="none" stroke="black"/></svg>'
    s_ccw = '<svg xmlns="http://www.w3.org/2000/svg"><path d="M20 20 L420 420 L420 20 Z" fill="none" stroke="black"/></svg>'
    s_dash_cw = '<svg xmlns="http://www.w3.org/2000/svg"><path d="M20 20 L420 20 L420 420 Z" fill="none" stroke="black" stroke-dasharray="10 5"/></svg>'
    s_dash_ccw = '<svg xmlns="http://www.w3.org/2000/svg"><path d="M20 20 L420 420 L420 20 Z" fill="none" stroke="black" stroke-dasharray="10 5"/></svg>'
    assert compare_svg(s_cw, s_ccw)[0]
    assert not compare_svg(s_dash_cw, s_dash_ccw)[0]

    # 4) AUD-064: Schema keyword validation & required sorting do not leak into literal default/const/enum/examples data
    sch_ref = {
        "inputSchema": {
            "type": "object",
            "required": ["b", "a"],
            "properties": {
                "cfg": {
                    "type": "object",
                    "default": {"maxLength": "auto", "required": ["z", "y"]},
                }
            },
        }
    }
    sch_reord_req = json.loads(json.dumps(sch_ref))
    sch_reord_req["inputSchema"]["required"] = ["a", "b"]
    sch_reord_def = json.loads(json.dumps(sch_ref))
    sch_reord_def["inputSchema"]["properties"]["cfg"]["default"]["required"] = ["y", "z"]
    assert compare_json(json.dumps(sch_ref), json.dumps(sch_ref))
    assert compare_json(json.dumps(sch_ref), json.dumps(sch_reord_req))
    assert not compare_json(json.dumps(sch_ref), json.dumps(sch_reord_def))


def test_round38_audit_fixes() -> None:
    # 1) AUD-061: Static unstyled SVG <circle> matches equal-axis <ellipse>; unequal axes and styled selector-sensitive circle fail
    s_circ = '<svg xmlns="http://www.w3.org/2000/svg" width="500" height="500"><circle cx="100" cy="100" r="30" fill="none" stroke="black"/></svg>'
    s_ell_eq = '<svg xmlns="http://www.w3.org/2000/svg" width="500" height="500"><ellipse cx="100" cy="100" rx="30" ry="30" fill="none" stroke="black"/></svg>'
    s_ell_neq = '<svg xmlns="http://www.w3.org/2000/svg" width="500" height="500"><ellipse cx="100" cy="100" rx="30" ry="20" fill="none" stroke="black"/></svg>'
    s_circ_css = '<svg xmlns="http://www.w3.org/2000/svg"><style>circle{stroke:red}</style><circle cx="100" cy="100" r="30"/></svg>'
    s_ell_css = '<svg xmlns="http://www.w3.org/2000/svg"><style>circle{stroke:red}</style><ellipse cx="100" cy="100" rx="30" ry="30"/></svg>'
    assert compare_svg(s_circ, s_ell_eq)[0]
    assert not compare_svg(s_circ, s_ell_neq)[0]
    assert not compare_svg(s_circ_css, s_ell_css)[0]

    # 2) AUD-062: URDF <dynamics> omitted damping/friction default to 0.0; explicit-zero matches omitted; nonzero/negative rejected
    base_j = (
        '<robot name="arm"><link name="a"/><link name="b"/>'
        '<joint name="j" type="revolute"><parent link="a"/><child link="b"/>'
        '<axis xyz="0 0 1"/><limit lower="-1" upper="1" effort="10" velocity="2"/>'
        '{dyn}</joint></robot>'
    )
    assert compare_urdf(base_j.format(dyn='<dynamics damping="10"/>'), base_j.format(dyn='<dynamics damping="10" friction="0"/>'))[0]
    assert compare_urdf(base_j.format(dyn=""), base_j.format(dyn='<dynamics damping="0" friction="0"/>'))[0]
    assert not compare_urdf(base_j.format(dyn='<dynamics damping="10"/>'), base_j.format(dyn='<dynamics damping="10" friction="0.00005"/>'))[0]
    assert not compare_urdf(base_j.format(dyn='<dynamics damping="10"/>'), base_j.format(dyn='<dynamics damping="10" friction="-1"/>'))[0]


def test_round40_audit_fixes(tmp_path: Path) -> None:
    # 1) AUD-061: Local JSON Schema $ref (#/$defs and #/definitions) matches inline equivalent across CLI JSON & MCP NDJSON
    vec3 = {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3}
    sch_inline = {
        "type": "object",
        "properties": {"origin": vec3, "axis": vec3},
        "required": ["origin", "axis"],
    }
    sch_defs = {
        "$defs": {"Vec3": vec3},
        "type": "object",
        "properties": {"origin": {"$ref": "#/$defs/Vec3"}, "axis": {"$ref": "#/$defs/Vec3"}},
        "required": ["axis", "origin"],
    }
    sch_definitions = {
        "definitions": {"Vec3": vec3},
        "type": "object",
        "properties": {"origin": {"$ref": "#/definitions/Vec3"}, "axis": {"$ref": "#/definitions/Vec3"}},
        "required": ["origin", "axis"],
    }
    sch_bad_len = {
        "$defs": {"Vec3": {**vec3, "maxItems": 4}},
        "type": "object",
        "properties": {"origin": {"$ref": "#/$defs/Vec3"}, "axis": {"$ref": "#/$defs/Vec3"}},
        "required": ["origin", "axis"],
    }
    sch_cycle = {
        "$defs": {"Node": {"type": "object", "properties": {"next": {"$ref": "#/$defs/Node"}}}},
        "$ref": "#/$defs/Node",
    }
    assert compare_json(json.dumps({"inputSchema": sch_inline}), json.dumps({"inputSchema": sch_defs}))
    assert compare_json(json.dumps({"inputSchema": sch_inline}), json.dumps({"inputSchema": sch_definitions}))
    assert not compare_json(json.dumps({"inputSchema": sch_inline}), json.dumps({"inputSchema": sch_bad_len}))
    assert compare_json(json.dumps({"inputSchema": sch_cycle}), json.dumps({"inputSchema": sch_cycle}))
    mcp_r = tmp_path / "mcp_r.txt"
    mcp_s = tmp_path / "mcp_s.txt"
    mcp_b = tmp_path / "mcp_b.txt"
    mcp_r.write_text(json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"tools": [{"name": "rotate", "inputSchema": sch_inline}]}}) + "\n", encoding="utf-8")
    mcp_s.write_text(json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"tools": [{"name": "rotate", "inputSchema": sch_defs}]}}) + "\n", encoding="utf-8")
    mcp_b.write_text(json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"tools": [{"name": "rotate", "inputSchema": sch_bad_len}]}}) + "\n", encoding="utf-8")
    assert compare_output_file("stdout.txt", mcp_r, mcp_s, Path("cli"))[0]
    assert not compare_output_file("stdout.txt", mcp_r, mcp_b, Path("cli"))[0]

    # 1b) AUD-061 modern $ref sibling conjunction: disjoint base-object extension passes, contradictory bounds rejected!
    rot_inline = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        "properties": {"origin": vec3, "angle": {"type": "number"}},
        "required": ["origin", "angle"],
    }
    rot_ext = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$defs": {
            "Located": {
                "type": "object",
                "properties": {"origin": vec3},
                "required": ["origin"],
            }
        },
        "$ref": "#/$defs/Located",
        "properties": {"angle": {"type": "number"}},
        "required": ["angle"],
    }
    rot_unsat = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$defs": {"BadVec": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 2}},
        "type": "object",
        "properties": {"origin": {"$ref": "#/$defs/BadVec", "maxItems": 3}, "angle": {"type": "number"}},
        "required": ["origin", "angle"],
    }
    assert compare_json(json.dumps({"inputSchema": rot_inline}), json.dumps({"inputSchema": rot_ext}))
    assert not compare_json(json.dumps({"inputSchema": rot_inline}), json.dumps({"inputSchema": rot_unsat}))
    mcp_ri = tmp_path / "mcp_ri.txt"
    mcp_re = tmp_path / "mcp_re.txt"
    mcp_ru = tmp_path / "mcp_ru.txt"
    mcp_ri.write_text(json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"tools": [{"name": "rotate", "inputSchema": rot_inline}]}}) + "\n", encoding="utf-8")
    mcp_re.write_text(json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"tools": [{"name": "rotate", "inputSchema": rot_ext}]}}) + "\n", encoding="utf-8")
    mcp_ru.write_text(json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"tools": [{"name": "rotate", "inputSchema": rot_unsat}]}}) + "\n", encoding="utf-8")
    assert compare_output_file("stdout.txt", mcp_ri, mcp_re, Path("cli"))[0]
    assert not compare_output_file("stdout.txt", mcp_ri, mcp_ru, Path("cli"))[0]

    # 1c) AUD-063: Extending a closed object schema (additionalProperties: false) with sibling properties is impossible & rejected;
    # genuine shared closed XYZ definition passes through both CLI and MCP!
    xyz_closed = {
        "type": "object",
        "properties": {"x": {"type": "number"}, "y": {"type": "number"}, "z": {"type": "number"}},
        "required": ["x", "y", "z"],
        "additionalProperties": False,
    }
    xy_closed = {
        "type": "object",
        "properties": {"x": {"type": "number"}, "y": {"type": "number"}},
        "required": ["x", "y"],
        "additionalProperties": False,
    }
    ref_xyz_cmd = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        "properties": {"origin": xyz_closed, "axis": xyz_closed},
        "required": ["origin", "axis"],
    }
    good_shared_xyz = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$defs": {"XYZ": xyz_closed},
        "type": "object",
        "properties": {"origin": {"$ref": "#/$defs/XYZ"}, "axis": {"$ref": "#/$defs/XYZ"}},
        "required": ["origin", "axis"],
    }
    bad_closed_ext = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$defs": {"XY": xy_closed},
        "type": "object",
        "properties": {
            "origin": {"$ref": "#/$defs/XY", "properties": {"z": {"type": "number"}}, "required": ["z"]},
            "axis": {"$ref": "#/$defs/XY", "properties": {"z": {"type": "number"}}, "required": ["z"]},
        },
        "required": ["origin", "axis"],
    }
    assert compare_json(json.dumps({"inputSchema": ref_xyz_cmd}), json.dumps({"inputSchema": good_shared_xyz}))
    assert not compare_json(json.dumps({"inputSchema": ref_xyz_cmd}), json.dumps({"inputSchema": bad_closed_ext}))
    mcp_x0 = tmp_path / "mcp_x0.txt"
    mcp_x1 = tmp_path / "mcp_x1.txt"
    mcp_x2 = tmp_path / "mcp_x2.txt"
    mcp_x0.write_text(json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"tools": [{"name": "rot", "inputSchema": ref_xyz_cmd}]}}) + "\n", encoding="utf-8")
    mcp_x1.write_text(json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"tools": [{"name": "rot", "inputSchema": good_shared_xyz}]}}) + "\n", encoding="utf-8")
    mcp_x2.write_text(json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"tools": [{"name": "rot", "inputSchema": bad_closed_ext}]}}) + "\n", encoding="utf-8")
    assert compare_output_file("stdout.txt", mcp_x0, mcp_x1, Path("cli"))[0]
    assert not compare_output_file("stdout.txt", mcp_x0, mcp_x2, Path("cli"))[0]

    # 1d) AUD-064: Use-site required & same-name property refinement on closed XYZ pass; missing z still fails!
    xyz_base = {
        "type": "object",
        "properties": {"x": {"type": "number"}, "y": {"type": "number"}, "z": {"type": "number"}},
        "additionalProperties": False,
    }
    use_site_req = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$defs": {"V": xyz_base},
        "type": "object",
        "properties": {
            "origin": {"$ref": "#/$defs/V", "required": ["x", "y", "z"]},
            "axis": {"$ref": "#/$defs/V", "required": ["x", "y", "z"]},
        },
        "required": ["origin", "axis"],
    }
    use_site_missing_z = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$defs": {"V": xyz_base},
        "type": "object",
        "properties": {
            "origin": {"$ref": "#/$defs/V", "required": ["x", "y"]},
            "axis": {"$ref": "#/$defs/V", "required": ["x", "y", "z"]},
        },
        "required": ["origin", "axis"],
    }
    ref_refined = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        "properties": {
            "origin": {
                "type": "object",
                "properties": {"x": {"type": "number", "minimum": 0}, "y": {"type": "number"}, "z": {"type": "number"}},
                "required": ["x", "y", "z"],
                "additionalProperties": False,
            }
        },
    }
    sub_refined = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$defs": {"V": xyz_base},
        "type": "object",
        "properties": {
            "origin": {"$ref": "#/$defs/V", "properties": {"x": {"minimum": 0}}, "required": ["x", "y", "z"]},
        },
    }
    assert compare_json(json.dumps({"inputSchema": ref_xyz_cmd}), json.dumps({"inputSchema": use_site_req}))
    assert not compare_json(json.dumps({"inputSchema": ref_xyz_cmd}), json.dumps({"inputSchema": use_site_missing_z}))
    assert compare_json(json.dumps({"inputSchema": ref_refined}), json.dumps({"inputSchema": sub_refined}))
    mcp_u0 = tmp_path / "mcp_u0.txt"
    mcp_u1 = tmp_path / "mcp_u1.txt"
    mcp_u2 = tmp_path / "mcp_u2.txt"
    mcp_u0.write_text(json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"tools": [{"name": "rot", "inputSchema": ref_xyz_cmd}]}}) + "\n", encoding="utf-8")
    mcp_u1.write_text(json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"tools": [{"name": "rot", "inputSchema": use_site_req}]}}) + "\n", encoding="utf-8")
    mcp_u2.write_text(json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"tools": [{"name": "rot", "inputSchema": use_site_missing_z}]}}) + "\n", encoding="utf-8")
    assert compare_output_file("stdout.txt", mcp_u0, mcp_u1, Path("cli"))[0]
    assert not compare_output_file("stdout.txt", mcp_u0, mcp_u2, Path("cli"))[0]

    # 2) AUD-062: Direct & nested-cancelling-scale circular ELLIPSE normalize to CIRCLE (full) and ARC (partial)
    def _nested_arc(sy_in: float, sy_out: float) -> str:
        return (
            "0\nSECTION\n2\nBLOCKS\n"
            "0\nBLOCK\n2\nB1\n10\n0\n20\n0\n"
            "0\nARC\n8\n0\n10\n0\n20\n0\n40\n100\n50\n0\n51\n90\n0\nENDBLK\n"
            "0\nBLOCK\n2\nB2\n10\n0\n20\n0\n"
            f"0\nINSERT\n8\n0\n2\nB1\n10\n0\n20\n0\n41\n1\n42\n{sy_in}\n0\nENDBLK\n"
            "0\nENDSEC\n"
            "0\nSECTION\n2\nENTITIES\n"
            f"0\nINSERT\n8\n0\n2\nB2\n10\n0\n20\n0\n41\n1\n42\n{sy_out}\n"
            "0\nENDSEC\n0\nEOF\n"
        )

    direct_arc = "0\nSECTION\n2\nENTITIES\n0\nARC\n8\n0\n10\n30\n20\n40\n40\n100\n50\n0\n51\n90\n0\nENDSEC\n0\nEOF\n"
    direct_ell_arc = (
        "0\nSECTION\n2\nENTITIES\n0\nELLIPSE\n8\n0\n"
        "10\n30\n20\n40\n30\n0\n11\n100\n21\n0\n31\n0\n40\n1.0\n41\n0\n42\n1.5707963267948966\n"
        "0\nENDSEC\n0\nEOF\n"
    )
    direct_ell_bad_sweep = direct_ell_arc.replace("1.5707963267948966", "3.141592653589793")
    direct_ell_noncirc = direct_ell_arc.replace("40\n1.0\n", "40\n0.5\n")
    direct_circle = "0\nSECTION\n2\nENTITIES\n0\nCIRCLE\n8\n0\n10\n30\n20\n40\n40\n100\n0\nENDSEC\n0\nEOF\n"
    direct_ell_full = direct_ell_arc.replace("1.5707963267948966", "6.283185307179586")
    assert compare_dxf(_nested_arc(1.0, 1.0), _nested_arc(0.5, 2.0))[0]
    assert compare_dxf(direct_arc, direct_ell_arc)[0]
    assert compare_dxf(direct_circle, direct_ell_full)[0]
    assert not compare_dxf(direct_arc, direct_ell_bad_sweep)[0]
    assert not compare_dxf(direct_arc, direct_ell_noncirc)[0]


def test_round44_dxf_straight_polyline_line_equivalence() -> None:
    hdr = "0\nSECTION\n2\nENTITIES\n"
    ftr = "0\nENDSEC\n0\nEOF\n"
    lw_one = "0\nLWPOLYLINE\n8\nVISIBLE\n90\n2\n70\n0\n10\n70\n20\n135\n10\n250\n20\n135\n"
    ln_one = "0\nLINE\n8\nVISIBLE\n10\n70\n20\n135\n11\n250\n21\n135\n"
    assert compare_dxf(hdr + lw_one + ftr, hdr + ln_one + ftr)[0]

    # Four-edge drawing mix (4 straight 2-vertex polylines replaced with LINEs + shared CIRCLE)
    edges_lw = "".join(
        f"0\nLWPOLYLINE\n8\nVISIBLE\n370\n35\n90\n2\n70\n0\n10\n{x0}\n20\n{y0}\n10\n{x1}\n20\n{y1}\n"
        for x0, y0, x1, y1 in ((70, 135, 250, 135), (250, 135, 250, 215), (250, 215, 70, 215), (70, 215, 70, 135))
    )
    edges_ln = "".join(
        f"0\nLINE\n8\nVISIBLE\n370\n35\n10\n{x0}\n20\n{y0}\n11\n{x1}\n21\n{y1}\n"
        for x0, y0, x1, y1 in ((70, 135, 250, 135), (250, 135, 250, 215), (250, 215, 70, 215), (70, 215, 70, 135))
    )
    circ = "0\nCIRCLE\n8\nVISIBLE\n10\n160\n20\n175\n40\n15\n"
    assert compare_dxf(hdr + edges_lw + circ + ftr, hdr + edges_ln + circ + ftr)[0]

    # Negative controls: nonzero bulge, nonzero width, and closed 2-vertex polyline stay distinct from LINE
    lw_bulge = "0\nLWPOLYLINE\n8\nVISIBLE\n90\n2\n70\n0\n10\n70\n20\n135\n42\n0.5\n10\n250\n20\n135\n"
    lw_wide = "0\nLWPOLYLINE\n8\nVISIBLE\n43\n2.0\n90\n2\n70\n0\n10\n70\n20\n135\n10\n250\n20\n135\n"
    lw_closed = "0\nLWPOLYLINE\n8\nVISIBLE\n90\n2\n70\n1\n10\n70\n20\n135\n10\n250\n20\n135\n"
    assert not compare_dxf(hdr + lw_bulge + ftr, hdr + ln_one + ftr)[0]
    assert not compare_dxf(hdr + lw_wide + ftr, hdr + ln_one + ftr)[0]
    assert not compare_dxf(hdr + lw_closed + ftr, hdr + ln_one + ftr)[0]

    # Unordered drawing.check view-records list normalizes deterministically
    chk_a = {"records": [{"limit": 100000, "records": 1855, "sheet": "dpzh1xxagsesp", "views": [{"records": 13, "view": "9syfrbq7ggpwz"}, {"records": 9, "view": "dg9n2brn32ktk"}]}]}
    chk_b = {"records": [{"limit": 100000, "records": 1855, "sheet": "9999999999999", "views": [{"records": 9, "view": "aaaaaaaaaaaaa"}, {"records": 13, "view": "bbbbbbbbbbbbb"}]}]}
    chk_bad = {"records": [{"limit": 100000, "records": 1855, "sheet": "9999999999999", "views": [{"records": 9, "view": "aaaaaaaaaaaaa"}, {"records": 14, "view": "bbbbbbbbbbbbb"}]}]}
    assert compare_json(json.dumps(chk_a), json.dumps(chk_b))
    assert not compare_json(json.dumps(chk_a), json.dumps(chk_bad))


def test_round45_dxf_closed_polyline_vs_lines_and_negatives() -> None:
    hdr = "0\nSECTION\n2\nENTITIES\n"
    ftr = "0\nENDSEC\n0\nEOF\n"
    # Closed 4-vertex rectangle LWPOLYLINE matches 4 individual LINEs and 5-vertex open-closed LWPOLYLINE
    rect_closed = (
        "0\nLWPOLYLINE\n8\nOUTLINE\n370\n35\n90\n4\n70\n1\n"
        "10\n0\n20\n0\n10\n100\n20\n0\n10\n100\n20\n60\n10\n0\n20\n60\n"
    )
    rect_open_5 = (
        "0\nLWPOLYLINE\n8\nOUTLINE\n370\n35\n90\n5\n70\n0\n"
        "10\n0\n20\n0\n10\n100\n20\n0\n10\n100\n20\n60\n10\n0\n20\n60\n10\n0\n20\n0\n"
    )
    rect_lines = "".join(
        f"0\nLINE\n8\nOUTLINE\n370\n35\n10\n{x0}\n20\n{y0}\n11\n{x1}\n21\n{y1}\n"
        for x0, y0, x1, y1 in ((0, 0, 100, 0), (100, 0, 100, 60), (100, 60, 0, 60), (0, 60, 0, 0))
    )
    assert compare_dxf(hdr + rect_closed + ftr, hdr + rect_lines + ftr)[0]
    assert compare_dxf(hdr + rect_closed + ftr, hdr + rect_open_5 + ftr)[0]

    # Missing closing edge (open 4-vertex polyline = 3 segments) and changed dimension MUST fail
    rect_missing_close = rect_closed.replace("70\n1\n", "70\n0\n")
    rect_wrong_dim = rect_closed.replace("10\n100\n", "10\n105\n")
    assert not compare_dxf(hdr + rect_closed + ftr, hdr + rect_missing_close + ftr)[0]
    assert not compare_dxf(hdr + rect_closed + ftr, hdr + rect_wrong_dim + ftr)[0]

    # Dashed/patterned polyline MUST NOT split into individual LINEs (dash phase continuity differs)
    dashed_hdr = (
        "0\nSECTION\n2\nTABLES\n0\nTABLE\n2\nLTYPE\n"
        "0\nLTYPE\n2\nDASHED\n73\n2\n40\n6.0\n49\n4.0\n49\n-2.0\n"
        "0\nENDTAB\n0\nENDSEC\n0\nSECTION\n2\nENTITIES\n"
    )
    rect_dashed_poly = (
        "0\nLWPOLYLINE\n8\nOUTLINE\n6\nDASHED\n90\n4\n70\n1\n"
        "10\n0\n20\n0\n10\n100\n20\n0\n10\n100\n20\n60\n10\n0\n20\n60\n"
    )
    rect_dashed_lines = "".join(
        f"0\nLINE\n8\nOUTLINE\n6\nDASHED\n10\n{x0}\n20\n{y0}\n11\n{x1}\n21\n{y1}\n"
        for x0, y0, x1, y1 in ((0, 0, 100, 0), (100, 0, 100, 60), (100, 60, 0, 60), (0, 60, 0, 0))
    )
    assert not compare_dxf(dashed_hdr + rect_dashed_poly + ftr, dashed_hdr + rect_dashed_lines + ftr)[0]


def test_round45_gltf_malformed_bare_base64_uri_does_not_raise(tmp_path: Path) -> None:
    # AUD-03: Overlong bare base64 string (no `data:` prefix) must return mismatch, never ENAMETOOLONG OSError
    ref_bin = tmp_path / "ref.bin"
    ref_bin.write_bytes(b"\x00" * 16)
    good_gltf = {
        "asset": {"version": "2.0"},
        "buffers": [{"uri": "ref.bin", "byteLength": 16}],
        "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": 16}],
    }
    bad_gltf = {
        "asset": {"version": "2.0"},
        "buffers": [{"uri": "A" * 600, "byteLength": 16}],
        "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": 16}],
    }
    rp = tmp_path / "ref.gltf"
    sp_bad = tmp_path / "bad.gltf"
    sp_ok = tmp_path / "ok.gltf"
    rp.write_text(json.dumps(good_gltf), encoding="utf-8")
    sp_bad.write_text(json.dumps(bad_gltf), encoding="utf-8")
    sp_ok.write_text(json.dumps(good_gltf), encoding="utf-8")
    ok_bad, why_bad = compare_gltf(rp, sp_bad)
    assert not ok_bad and "sub_gltf_invalid_buffer_uri" in why_bad
    # Subsequent valid comparison still succeeds cleanly
    assert compare_gltf(rp, sp_ok)[0]


def test_round45_schema_unordered_keywords_and_mcp_tools_list_order(tmp_path: Path) -> None:
    # AUD-06: enum, type array, anyOf, allOf, oneOf compare as multisets while literal nested arrays & prefixItems stay positional
    s_ref = {
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {"enum": ["fast", "fine", [1, 2]]},
                "opt": {"type": ["string", "null"]},
                "shape": {"oneOf": [{"type": "number"}, {"type": "string"}]},
                "tuple": {"type": "array", "prefixItems": [{"type": "number"}, {"type": "string"}]},
            },
        }
    }
    s_reordered = {
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {"enum": [[1, 2], "fine", "fast"]},
                "opt": {"type": ["null", "string"]},
                "shape": {"oneOf": [{"type": "string"}, {"type": "number"}]},
                "tuple": {"type": "array", "prefixItems": [{"type": "number"}, {"type": "string"}]},
            },
        }
    }
    assert compare_json(json.dumps(s_ref), json.dumps(s_reordered))
    # Reordering literal array INSIDE enum must fail
    s_bad_lit = json.loads(json.dumps(s_reordered))
    s_bad_lit["inputSchema"]["properties"]["mode"]["enum"][0] = [2, 1]
    assert not compare_json(json.dumps(s_ref), json.dumps(s_bad_lit))
    # Reordering tuple prefixItems must fail
    s_bad_tup = json.loads(json.dumps(s_reordered))
    s_bad_tup["inputSchema"]["properties"]["tuple"]["prefixItems"].reverse()
    assert not compare_json(json.dumps(s_ref), json.dumps(s_bad_tup))
    # Multiplicity in enum must be preserved
    m1 = {"inputSchema": {"enum": ["a", "a", "b"]}}
    m2 = {"inputSchema": {"enum": ["a", "b", "b"]}}
    assert not compare_json(json.dumps(m1), json.dumps(m2))

    # AUD-07: MCP tools/list reordered tools match; modified schema or duplicate tool names fail
    t_a = {"name": "alpha", "description": "A", "inputSchema": {"type": "object", "properties": {"x": {"type": ["number", "null"]}}}}
    t_b = {"name": "beta", "description": "B", "inputSchema": {"type": "object", "properties": {"y": {"enum": [1, 2]}}}}
    msg1 = json.dumps({"jsonrpc": "2.0", "id": 2, "result": {"tools": [t_a, t_b]}}) + "\n"
    msg2 = json.dumps({"jsonrpc": "2.0", "id": 2, "result": {"tools": [t_b, t_a]}}) + "\n"
    msg_dup = json.dumps({"jsonrpc": "2.0", "id": 2, "result": {"tools": [t_a, t_a]}}) + "\n"
    p1, p2, pd = tmp_path / "m1.txt", tmp_path / "m2.txt", tmp_path / "md.txt"
    p1.write_text(msg1, encoding="utf-8")
    p2.write_text(msg2, encoding="utf-8")
    pd.write_text(msg_dup, encoding="utf-8")
    assert compare_output_file("stdout.txt", p1, p2, Path("cli"))[0]
    assert not compare_output_file("stdout.txt", p1, pd, Path("cli"))[0]


def test_round45_svg_arc_loop_and_disjoint_stroke_subpaths() -> None:
    # AUD-09: 2-arc complete circle/ellipse path matches <circle>/<ellipse>; disjoint unfilled stroke subpaths match separate paths
    s_circle = '<svg xmlns="http://www.w3.org/2000/svg"><circle cx="20" cy="30" r="10" fill="none" stroke="black"/></svg>'
    s_arcs = '<svg xmlns="http://www.w3.org/2000/svg"><path d="M 30 30 A 10 10 0 1 0 10 30 A 10 10 0 1 0 30 30 Z" fill="none" stroke="black"/></svg>'
    assert compare_svg(s_circle, s_arcs)[0]

    s_ell = '<svg xmlns="http://www.w3.org/2000/svg"><ellipse cx="20" cy="30" rx="12" ry="6" fill="none" stroke="black"/></svg>'
    s_ell_arcs = '<svg xmlns="http://www.w3.org/2000/svg"><path d="M 32 30 A 12 6 0 1 0 8 30 A 12 6 0 1 0 32 30 Z" fill="none" stroke="black"/></svg>'
    assert compare_svg(s_ell, s_ell_arcs)[0]

    # Disjoint unfilled opaque stroke subpaths in one <path> match separate <line> + <circle>
    s_sep = '<svg xmlns="http://www.w3.org/2000/svg"><g fill="none" stroke="#000"><line x1="0" y1="0" x2="50" y2="0"/><circle cx="20" cy="30" r="10"/></g></svg>'
    s_comb = '<svg xmlns="http://www.w3.org/2000/svg"><path fill="none" stroke="black" d="M 50 0 L 0 0 M 30 30 A 10 10 0 1 0 10 30 A 10 10 0 1 0 30 30 Z"/></svg>'
    assert compare_svg(s_sep, s_comb)[0]

    # Negative controls: filled multi-subpath, translucent stroke, and dashed stroke MUST NOT split
    s_fill_sep = '<svg xmlns="http://www.w3.org/2000/svg"><path fill="#ff0000" d="M 0 0 L 10 0 L 10 10 Z"/><path fill="#ff0000" d="M 20 0 L 30 0 L 30 10 Z"/></svg>'
    s_fill_comb = '<svg xmlns="http://www.w3.org/2000/svg"><path fill="#ff0000" d="M 0 0 L 10 0 L 10 10 Z M 20 0 L 30 0 L 30 10 Z"/></svg>'
    assert not compare_svg(s_fill_sep, s_fill_comb)[0]

    s_alpha_sep = '<svg xmlns="http://www.w3.org/2000/svg"><line x1="0" y1="0" x2="10" y2="0" fill="none" stroke="black" stroke-opacity="0.5"/><line x1="20" y1="0" x2="30" y2="0" fill="none" stroke="black" stroke-opacity="0.5"/></svg>'
    s_alpha_comb = '<svg xmlns="http://www.w3.org/2000/svg"><path fill="none" stroke="black" stroke-opacity="0.5" d="M 0 0 L 10 0 M 20 0 L 30 0"/></svg>'
    assert not compare_svg(s_alpha_sep, s_alpha_comb)[0]

    s_dash_sep = '<svg xmlns="http://www.w3.org/2000/svg"><line x1="0" y1="0" x2="10" y2="0" fill="none" stroke="black" stroke-dasharray="4 2"/><line x1="20" y1="0" x2="30" y2="0" fill="none" stroke="black" stroke-dasharray="4 2"/></svg>'
    s_dash_comb = '<svg xmlns="http://www.w3.org/2000/svg"><path fill="none" stroke="black" stroke-dasharray="4 2" d="M 0 0 L 10 0 M 20 0 L 30 0"/></svg>'
    assert not compare_svg(s_dash_sep, s_dash_comb)[0]


def test_round45_build_timeout_interrupts_open_pipe_descendant(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # AUD-01: A descendant holding stdout open must not stall test_build past build_timeout
    import subprocess as _sp

    from verifier.checks import test_build as tb
    from verifier.contracts import VerificationContext

    src = tmp_path / "src"
    src.mkdir()
    script = src / "compile.sh"
    script.write_text("#!/bin/sh\n(sleep 30) &\necho started\nsleep 30\n", encoding="utf-8")
    script.chmod(0o755)
    run_dir = tmp_path / "run"
    out_dir = tmp_path / "out"
    run_dir.mkdir()
    out_dir.mkdir()
    ctx = VerificationContext(
        app=src,
        data=tmp_path / "data",
        gold=tmp_path / "gold",
        here=tmp_path / "here",
        output=out_dir,
        run=run_dir,
        uid=os.getuid(),
        workers=1,
        build_timeout=1,
        grade_timeout=60,
        cua_timeout=60,
    )
    real_popen = _sp.Popen
    spawned: list[_sp.Popen] = []

    def _local_popen(*args, **kwargs):
        kwargs.pop("user", None)
        kwargs.pop("group", None)
        kwargs.pop("extra_groups", None)
        kwargs["start_new_session"] = True
        p = real_popen(*args, **kwargs)
        spawned.append(p)
        return p

    def _kill_spawned(_u: int) -> None:
        for p in spawned:
            try:
                os.killpg(p.pid, 9)
            except OSError:
                pass

    monkeypatch.setattr(tb, "kill_user", _kill_spawned)
    monkeypatch.setattr(tb, "clean_world_tmp", lambda: None)
    monkeypatch.setattr(tb, "prepare_source", lambda _p: (None, 0))
    monkeypatch.setattr(tb, "netns_works", lambda _u: False)
    monkeypatch.setattr(tb.os, "chown", lambda *_a, **_kw: None)
    monkeypatch.setattr(tb.subprocess, "run", lambda *_a, **_kw: _sp.CompletedProcess([], 0))
    monkeypatch.setattr(tb.subprocess, "Popen", _local_popen)
    t0 = time.monotonic()
    res = tb.test_build(ctx)
    elapsed = time.monotonic() - t0
    assert res.status == "failed" and "timed out" in res.explanation.lower()
    assert elapsed < 3.0, f"test_build hung past timeout ({elapsed:.2f}s)"


def test_round45_allow_errors_flag_threaded_to_gold_eval(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # coverage/F15: allow_errors=True passes --allow-errors to gold eval while default stays strict
    from verifier import compare as cmp_mod

    monkeypatch.setattr(cmp_mod.os, "geteuid", lambda: 1000)
    fake_cli = tmp_path / "fake-cli"
    fake_cli.write_text(
        "#!/bin/sh\n"
        "if [ \"$1\" = \"eval\" ] && [ \"$2\" = \"--allow-errors\" ]; then\n"
        "  printf '{\"body_count\":1,\"errors\":[{\"feature\":\"Fillet1\"}]}\\n'\n"
        "  exit 0\n"
        "fi\n"
        "echo 'feature Fillet1 failed' >&2\n"
        "exit 1\n",
        encoding="utf-8",
    )
    fake_cli.chmod(0o755)
    ref_sc = tmp_path / "ref.sc"
    sub_sc = tmp_path / "sub.sc"
    ref_sc.write_bytes(b"PK_REF_BYTES")
    sub_sc.write_bytes(b"PK_SUB_REPACKED_BYTES")
    ok_strict, why_strict = compare_output_file("ff_yes.sc", ref_sc, sub_sc, fake_cli)
    assert not ok_strict and "rc=1" in why_strict
    ok_allow, why_allow = compare_output_file("ff_yes.sc", ref_sc, sub_sc, fake_cli, allow_errors=True)
    assert ok_allow and why_allow == "cad_eval_match"


def test_round45_cua_inspect_readonly_original_integrity(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    # 13/readonly-source-integrity + coverage/F14: ORIGINAL_UNCHANGED compares settled bytes against immutable starter
    import importlib.util

    spec = importlib.util.spec_from_file_location("cua_inspect_r45", TASK_ROOT / "tests/cua/inspect.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    orig_root = tmp_path / "orig"
    sub_root = tmp_path / "sub"
    ref_root = tmp_path / "ref"
    for r in (orig_root, sub_root, ref_root):
        (r / "part_param").mkdir(parents=True)
    (orig_root / "part_param/note.txt").write_bytes(b"IMMUTABLE_STARTER_BYTES")
    (sub_root / "part_param/note.txt").write_bytes(b"IMMUTABLE_STARTER_BYTES")
    (ref_root / "part_param/note.txt").write_bytes(b"IMMUTABLE_STARTER_BYTES")

    monkeypatch.setattr(mod, "ORIG_ROOT", orig_root)
    monkeypatch.setattr(mod, "SUB_ROOT", sub_root)
    monkeypatch.setattr(mod, "REF_ROOT", ref_root)
    monkeypatch.setattr(sys, "argv", ["inspect", "part_param/note.txt"])
    assert mod.main() == 0
    out_same = capsys.readouterr().out
    assert "ORIGINAL_UNCHANGED: SAME (sub_matches_starter=True ref_matches_starter=True)" in out_same

    # Rewritten original with different bytes MUST report ORIGINAL_UNCHANGED: MODIFIED
    (sub_root / "part_param/note.txt").write_bytes(b"REWRITTEN_WITH_DIFFERENT_DOC_NAME")
    assert mod.main() == 0
    out_mod = capsys.readouterr().out
    assert "ORIGINAL_UNCHANGED: MODIFIED (sub_matches_starter=False ref_matches_starter=True)" in out_mod


def test_round46_step_product_arity_and_typed_refs(tmp_path: Path) -> None:
    # 09_step_export_parity/step-product-validity: validate PRODUCT arity, nonempty contexts, and category/formation refs
    valid_step = (
        "ISO-10303-21;\n"
        "HEADER;\n"
        "FILE_DESCRIPTION(('SolidCraft'),'2;1');\n"
        "FILE_NAME('p.step','2026-01-01T00:00:00',('a'),('o'),'p','s','');\n"
        "FILE_SCHEMA(('AP242_MANAGED_MODEL_BASED_3D_ENGINEERING_MIM_LF'));\n"
        "ENDSEC;\n"
        "DATA;\n"
        "#10=CARTESIAN_POINT('',(0.,0.,0.));\n"
        "#11=APPLICATION_CONTEXT('automotive design');\n"
        "#12=PRODUCT_CONTEXT('',#11,'mechanical');\n"
        "#13=PRODUCT('RenamedPart','RenamedPart','',(#12));\n"
        "#14=PRODUCT_DEFINITION_FORMATION('','',#13);\n"
        "#15=PRODUCT_DEFINITION_CONTEXT('part definition',#11,'design');\n"
        "#16=PRODUCT_DEFINITION('design','',#14,#15);\n"
        "#17=PRODUCT_DEFINITION_SHAPE('','',#16);\n"
        "#18=PRODUCT_RELATED_PRODUCT_CATEGORY('part',$,(#13));\n"
        "ENDSEC;\n"
        "END-ISO-10303-21;\n"
    )
    p_ok = tmp_path / "ok.step"
    p_ok.write_text(valid_step, encoding="utf-8")
    assert validate_step_file(p_ok)[0]

    # Malformed empty PRODUCT() must fail
    p_empty = tmp_path / "empty_prod.step"
    p_empty.write_text(valid_step.replace("#13=PRODUCT('RenamedPart','RenamedPart','',(#12));", "#13=PRODUCT();"), encoding="utf-8")
    assert not validate_step_file(p_empty)[0]

    # PRODUCT with empty context list () must fail
    p_noctx = tmp_path / "noctx_prod.step"
    p_noctx.write_text(valid_step.replace("(#12)", "()"), encoding="utf-8")
    assert not validate_step_file(p_noctx)[0]

    # PRODUCT_RELATED_PRODUCT_CATEGORY pointing to CARTESIAN_POINT #10 must fail
    p_badcat = tmp_path / "bad_cat.step"
    p_badcat.write_text(valid_step.replace("(#13));", "(#10));"), encoding="utf-8")
    assert not validate_step_file(p_badcat)[0]

    # PRODUCT_DEFINITION_FORMATION pointing to CARTESIAN_POINT #10 must fail
    p_badform = tmp_path / "bad_form.step"
    p_badform.write_text(valid_step.replace("#14=PRODUCT_DEFINITION_FORMATION('','',#13);", "#14=PRODUCT_DEFINITION_FORMATION('','',#10);"), encoding="utf-8")
    assert not validate_step_file(p_badform)[0]


def test_round46_compare_respects_grading_deadline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # AUD-02: compare_output_file and eval_cad_with_gold must enforce monotonic deadline without launching past expiry
    from verifier import compare as cmp_mod

    monkeypatch.setattr(cmp_mod.os, "geteuid", lambda: 1000)
    slow_cli = tmp_path / "slow-cli"
    slow_cli.write_text("#!/bin/sh\nsleep 5\nprintf '{\"body_count\":1}\\n'\n", encoding="utf-8")
    slow_cli.chmod(0o755)
    f1 = tmp_path / "a.sc"
    f2 = tmp_path / "b.sc"
    f1.write_bytes(b"AAA")
    f2.write_bytes(b"BBB")

    # Already-expired deadline returns immediately
    ok_exp, why_exp = compare_output_file("a.sc", f1, f2, slow_cli, deadline=time.monotonic() - 1.0)
    assert not ok_exp and why_exp == "grade_budget_exhausted"

    # Short remaining deadline interrupts slow evaluator cleanly
    t0 = time.monotonic()
    ok_short, why_short = compare_output_file("a.sc", f1, f2, slow_cli, deadline=t0 + 0.15)
    elapsed = time.monotonic() - t0
    assert not ok_short and why_short == "grade_budget_exhausted"
    assert elapsed < 1.5, f"compare_output_file ignored deadline ({elapsed:.2f}s)"


def test_round46_mcp_http_sse_framing_and_notification_validation(tmp_path: Path) -> None:
    # AUD-08 + AUD-12: Verify generated HTTP collector across fixed-length, close, chunked, live idle SSE,
    # duplicate SSE rejection, and authenticated notification error/contradictory-response rejection.
    import http.client
    import socket

    sys.path.insert(0, str(TASK_ROOT / "scripts/harvest"))
    import gen_cases

    gen_cases.add_synthetic_cases(TASK_ROOT, tmp_path / "cases")
    spec = json.loads((tmp_path / "cases/mcp_sdk_plugins/mcp_streamable_http/case.json").read_text(encoding="utf-8"))
    script = spec["script"]
    py_body = script.split("<<'PY'\n", 1)[1].split("\nPY\n", 1)[0]
    # Extract helper definitions from `completed_ids = set()` up to `st_none`
    helper_src = "\n".join(ln[4:] for ln in py_body.splitlines() if ln.startswith("    "))
    helper_src = "completed_ids = set()" + helper_src.split("completed_ids = set()", 1)[1].split("st_none, _, _ = post_raw", 1)[0]
    ns: dict = {}
    exec(
        "import json, socket, time, urllib.error, urllib.request\n"
        "deadline = time.monotonic() + 30.0\n"
        "info = {'url': 'http://127.0.0.1:0/mcp', 'token': 'tok'}\n"
        + helper_src,
        ns,
    )
    read_sse = ns["_read_sse_stream"]
    validate_msg = ns["_validate_msg"]
    completed_ids = ns["completed_ids"]

    sse_payload = (
        b": keepalive comment\r\n"
        b"event: message\r\n"
        b'data: {"jsonrpc":"2.0","id":2,\r\n'
        b'data: "result":{"tools":[{"name":"box"}]}}\r\n'
        b"\r\n"
    )

    def _run_wire(raw_http: bytes, *, keep_open: bool = False) -> tuple[http.client.HTTPResponse, socket.socket, threading.Thread]:
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", 0))
        port = srv.getsockname()[1]
        srv.listen(1)
        stop_ev = threading.Event()

        def _serve() -> None:
            conn, _ = srv.accept()
            buf = b""
            while b"\r\n\r\n" not in buf:
                chunk_r = conn.recv(4096)
                if not chunk_r:
                    break
                buf += chunk_r
            if not buf.endswith(b"{}"):
                try:
                    conn.settimeout(0.1)
                    conn.recv(4096)
                except OSError:
                    pass
            conn.sendall(raw_http)
            if keep_open:
                stop_ev.wait(2.0)
            try:
                conn.shutdown(socket.SHUT_WR)
            except OSError:
                pass
            conn.close()
            srv.close()

        th = threading.Thread(target=_serve, daemon=True)
        th.start()
        hc = http.client.HTTPConnection("127.0.0.1", port, timeout=2.0)
        hc.request("POST", "/mcp", body=b"{}")
        resp = hc.getresponse()
        return resp, stop_ev, th

    # 1) Fixed Content-Length
    completed_ids.clear()
    hdr_fixed = f"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nContent-Length: {len(sse_payload)}\r\n\r\n".encode()
    r1, ev1, t1 = _run_wire(hdr_fixed + sse_payload)
    m1 = read_sse(r1, 2, 2.0)
    r1.close()
    ev1.set()
    t1.join(2)
    assert m1["id"] == 2 and m1["result"]["tools"][0]["name"] == "box"

    # 2) Close-delimited
    completed_ids.clear()
    hdr_close = b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\n\r\n"
    r2, ev2, t2 = _run_wire(hdr_close + sse_payload)
    m2 = read_sse(r2, 2, 2.0)
    r2.close()
    ev2.set()
    t2.join(2)
    assert m2["id"] == 2

    # 3) Chunked
    completed_ids.clear()
    chunk = f"{len(sse_payload):x}\r\n".encode() + sse_payload + b"\r\n0\r\n\r\n"
    hdr_chunked = b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nTransfer-Encoding: chunked\r\n\r\n"
    r3, ev3, t3 = _run_wire(hdr_chunked + chunk)
    m3 = read_sse(r3, 2, 2.0)
    r3.close()
    ev3.set()
    t3.join(2)
    assert m3["id"] == 2

    # 4) Live persistent idle SSE (stays open after matching event — must NOT raise TimeoutError!)
    completed_ids.clear()
    live_chunk = f"{len(sse_payload):x}\r\n".encode() + sse_payload + b"\r\n"
    t0 = time.monotonic()
    r4, ev4, t4 = _run_wire(hdr_chunked + live_chunk, keep_open=True)
    m4 = read_sse(r4, 2, 2.0)
    r4.close()
    ev4.set()
    t4.join(2)
    assert m4["id"] == 2 and (time.monotonic() - t0) < 1.0

    # 5) Duplicate contradictory response in SSE stream MUST fail!
    completed_ids.clear()
    dup_payload = sse_payload + b'data: {"jsonrpc":"2.0","id":2,"error":{"code":-32000,"message":"dup"}}\r\n\r\n'
    hdr_dup = f"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nContent-Length: {len(dup_payload)}\r\n\r\n".encode()
    r5, ev5, t5 = _run_wire(hdr_dup + dup_payload)
    with pytest.raises(AssertionError, match="duplicate"):
        read_sse(r5, 2, 2.0)
    r5.close()
    ev5.set()
    t5.join(2)

    # 6) Authenticated notification response validation MUST reject id:null error and contradictory completed id:1
    completed_ids.clear()
    completed_ids.add((int, 1))
    with pytest.raises(AssertionError):
        validate_msg({"jsonrpc": "2.0", "id": None, "error": {"code": -32601, "message": "method not found"}}, None)
    with pytest.raises(AssertionError):
        validate_msg({"jsonrpc": "2.0", "id": 1, "error": {"code": -32000, "message": "contradictory"}}, None)
    # Legitimate server notification without id/result/error is allowed
    assert validate_msg({"jsonrpc": "2.0", "method": "notifications/message", "params": {}}, None) is None


def test_round47_dxf_header_and_layer_subclasses_and_step_def_context(tmp_path: Path) -> None:
    # 1) 06/sheet_dxf_header_validity: invalid $EXTMAX group type and out-of-range $INSUNITS rejected
    dxf_ok = (
        "0\nSECTION\n2\nHEADER\n"
        "9\n$ACADVER\n1\nAC1015\n"
        "9\n$INSUNITS\n70\n4\n"
        "9\n$EXTMIN\n10\n0.0\n20\n0.0\n30\n0.0\n"
        "9\n$EXTMAX\n10\n100.0\n20\n50.0\n30\n0.0\n"
        "0\nENDSEC\n"
        "0\nSECTION\n2\nTABLES\n0\nTABLE\n2\nLAYER\n5\n2\n100\nAcDbSymbolTable\n"
        "0\nLAYER\n5\n10\n100\nAcDbSymbolTableRecord\n100\nAcDbLayerTableRecord\n2\nOUTLINE\n70\n0\n62\n7\n"
        "0\nENDTAB\n0\nENDSEC\n"
        "0\nSECTION\n2\nENTITIES\n"
        "0\nLINE\n5\n20\n100\nAcDbEntity\n8\nOUTLINE\n100\nAcDbLine\n10\n0.0\n20\n0.0\n11\n100.0\n21\n0.0\n"
        "0\nENDSEC\n0\nEOF\n"
    )
    assert compare_dxf(dxf_ok, dxf_ok)[0]
    # Different valid cached $EXTMAX values still match
    assert compare_dxf(dxf_ok, dxf_ok.replace("10\n100.0\n20\n50.0", "10\n105.0\n20\n55.0"))[0]
    # Corrupted $EXTMAX X group (1 / string instead of 10 / float) MUST be invalid DXF
    bad_ext = dxf_ok.replace("9\n$EXTMAX\n10\n100.0", "9\n$EXTMAX\n1\nnot a coordinate")
    ok_be, _, info_be = compare_dxf(dxf_ok, bad_ext)
    assert not ok_be and not info_be["sub_valid"]
    # Out-of-range $INSUNITS (999999) MUST be invalid DXF
    bad_ins = dxf_ok.replace("9\n$INSUNITS\n70\n4", "9\n$INSUNITS\n70\n999999")
    ok_bi, _, info_bi = compare_dxf(dxf_ok, bad_ins)
    assert not ok_bi and not info_bi["sub_valid"]
    # Valid inches (1) vs mm (4) stays valid DXF and fails as units mismatch
    inch_dxf = dxf_ok.replace("9\n$INSUNITS\n70\n4", "9\n$INSUNITS\n70\n1")
    ok_in, why_in, info_in = compare_dxf(dxf_ok, inch_dxf)
    assert not ok_in and info_in["sub_valid"] and "dxf_units_mismatch" in why_in

    # 2) 08/dxf-layer-subclasses: bad or missing AC1015 LAYER subclass markers rejected; R12 without markers allowed
    bad_layer_sc = dxf_ok.replace("AcDbLayerTableRecord", "AcDbCircle")
    ok_lsc, _, info_lsc = compare_dxf(dxf_ok, bad_layer_sc)
    assert not ok_lsc and not info_lsc["sub_valid"]
    missing_layer_sc = dxf_ok.replace("100\nAcDbLayerTableRecord\n", "")
    ok_lm, _, info_lm = compare_dxf(dxf_ok, missing_layer_sc)
    assert not ok_lm and not info_lm["sub_valid"]
    # Older AC1009 without subclass markers remains valid
    dxf_r12 = (
        "0\nSECTION\n2\nHEADER\n9\n$ACADVER\n1\nAC1009\n9\n$INSUNITS\n70\n4\n0\nENDSEC\n"
        "0\nSECTION\n2\nTABLES\n0\nTABLE\n2\nLAYER\n0\nLAYER\n2\nOUTLINE\n70\n0\n62\n7\n0\nENDTAB\n0\nENDSEC\n"
        "0\nSECTION\n2\nENTITIES\n0\nLINE\n8\nOUTLINE\n10\n0.0\n20\n0.0\n11\n100.0\n21\n0.0\n0\nENDSEC\n0\nEOF\n"
    )
    assert compare_dxf(dxf_r12, dxf_r12)[0]

    # 3) 09/step-definition-context-validity: empty or wrong-target PRODUCT_DEFINITION_CONTEXT rejected
    step_ok = (
        "ISO-10303-21;\nHEADER;\n"
        "FILE_DESCRIPTION(('SolidCraft'),'2;1');\n"
        "FILE_NAME('p.step','2026-01-01T00:00:00',('a'),('o'),'p','s','');\n"
        "FILE_SCHEMA(('AP242_MANAGED_MODEL_BASED_3D_ENGINEERING_MIM_LF'));\n"
        "ENDSEC;\nDATA;\n"
        "#10=CARTESIAN_POINT('',(0.,0.,0.));\n"
        "#11=APPLICATION_CONTEXT('automotive design');\n"
        "#12=PRODUCT_CONTEXT('',#11,'mechanical');\n"
        "#13=PRODUCT('PartA','PartA','',(#12));\n"
        "#14=PRODUCT_DEFINITION_FORMATION('','',#13);\n"
        "#15=PRODUCT_DEFINITION_CONTEXT('part definition',#11,'design');\n"
        "#16=PRODUCT_DEFINITION('design','',#14,#15);\n"
        "#17=PRODUCT_DEFINITION_SHAPE('','',#16);\n"
        "ENDSEC;\nEND-ISO-10303-21;\n"
    )
    p_relab = tmp_path / "relab_ctx.step"
    p_relab.write_text(step_ok.replace("'part definition',#11,'design'", "'custom def',#11,'manufacturing'"), encoding="utf-8")
    assert validate_step_file(p_relab)[0]
    p_empty_ctx = tmp_path / "empty_ctx.step"
    p_empty_ctx.write_text(step_ok.replace("PRODUCT_DEFINITION_CONTEXT('part definition',#11,'design')", "PRODUCT_DEFINITION_CONTEXT()"), encoding="utf-8")
    assert not validate_step_file(p_empty_ctx)[0]
    p_wrong_ctx = tmp_path / "wrong_ctx.step"
    p_wrong_ctx.write_text(step_ok.replace("PRODUCT_DEFINITION_CONTEXT('part definition',#11,'design')", "PRODUCT_DEFINITION_CONTEXT('part definition',#10,'design')"), encoding="utf-8")
    assert not validate_step_file(p_wrong_ctx)[0]


def test_round47_supervised_compare_worker_interrupts_large_json_at_deadline(tmp_path: Path) -> None:
    # AUD-02: Interruptible _CompareWorker stops even pure-Python large JSON comparisons promptly at deadline
    from verifier.grade import _CompareWorker

    big_obj = {"items": [{"k": i, "v": "x" * 200} for i in range(25000)]}
    raw = json.dumps(big_obj)
    f1 = tmp_path / "big1.json"
    f2 = tmp_path / "big2.json"
    f1.write_text(raw, encoding="utf-8")
    f2.write_text(raw, encoding="utf-8")

    worker = _CompareWorker(TASK_ROOT / "tests")
    try:
        t0 = time.monotonic()
        ok, why = worker.compare(
            "big.json", f1, f2, Path("cli"), (), (),
            is_gui=False, allow_errors=False, deadline=t0 + 0.15,
        )
        elapsed = time.monotonic() - t0
        assert not ok and why == "grade_budget_exhausted"
        assert elapsed < 1.5, f"_CompareWorker overran deadline ({elapsed:.2f}s)"
    finally:
        worker.close()


def test_round48_dxf_int16_measurement_ltype_and_step_context_links(tmp_path: Path) -> None:
    # 1) 06/sheet_dxf_header_validity: group-70 16-bit overflow & $MEASUREMENT domain {0, 1}
    dxf_ok = (
        "0\nSECTION\n2\nHEADER\n9\n$ACADVER\n1\nAC1015\n9\n$INSUNITS\n70\n4\n9\n$MEASUREMENT\n70\n1\n0\nENDSEC\n"
        "0\nSECTION\n2\nTABLES\n"
        "0\nTABLE\n2\nLTYPE\n5\n5\n100\nAcDbSymbolTable\n0\nLTYPE\n5\n20\n100\nAcDbSymbolTableRecord\n100\nAcDbLinetypeTableRecord\n2\nCONTINUOUS\n70\n0\n3\nSolid\n72\n65\n73\n0\n40\n0.0\n0\nENDTAB\n"
        "0\nTABLE\n2\nLAYER\n5\n2\n100\nAcDbSymbolTable\n0\nLAYER\n5\n10\n100\nAcDbSymbolTableRecord\n100\nAcDbLayerTableRecord\n2\nOUTLINE\n70\n0\n62\n7\n0\nENDTAB\n"
        "0\nENDSEC\n"
        "0\nSECTION\n2\nENTITIES\n0\nLINE\n5\n30\n100\nAcDbEntity\n8\nOUTLINE\n100\nAcDbLine\n10\n0.0\n20\n0.0\n11\n50.0\n21\n0.0\n0\nENDSEC\n0\nEOF\n"
    )
    assert compare_dxf(dxf_ok, dxf_ok)[0]
    # Valid $MEASUREMENT=0 vs 1 (or omitted) stays valid and matches when $INSUNITS matches
    dxf_m0 = dxf_ok.replace("9\n$MEASUREMENT\n70\n1\n", "9\n$MEASUREMENT\n70\n0\n")
    dxf_nom = dxf_ok.replace("9\n$MEASUREMENT\n70\n1\n", "")
    assert compare_dxf(dxf_ok, dxf_m0)[0]
    assert compare_dxf(dxf_ok, dxf_nom)[0]
    # Group 70 overflow (999999) or out-of-domain $MEASUREMENT=2 MUST be invalid
    for bad_m in ("999999", "2"):
        bad_dxf = dxf_ok.replace("9\n$MEASUREMENT\n70\n1\n", f"9\n$MEASUREMENT\n70\n{bad_m}\n")
        ok_m, _, info_m = compare_dxf(dxf_ok, bad_dxf)
        assert not ok_m and not info_m["sub_valid"]

    # 2) 08/dxf-ltype-subclasses: bad or missing AC1015 LTYPE subclass markers rejected; R12 without markers allowed
    bad_lt = dxf_ok.replace("AcDbLinetypeTableRecord", "AcDbCircle")
    ok_blt, _, info_blt = compare_dxf(dxf_ok, bad_lt)
    assert not ok_blt and not info_blt["sub_valid"]
    miss_lt = dxf_ok.replace("100\nAcDbLinetypeTableRecord\n", "")
    ok_mlt, _, info_mlt = compare_dxf(dxf_ok, miss_lt)
    assert not ok_mlt and not info_mlt["sub_valid"]
    dxf_r12_lt = (
        "0\nSECTION\n2\nHEADER\n9\n$ACADVER\n1\nAC1009\n9\n$INSUNITS\n70\n4\n0\nENDSEC\n"
        "0\nSECTION\n2\nTABLES\n0\nTABLE\n2\nLTYPE\n0\nLTYPE\n2\nCONTINUOUS\n70\n0\n73\n0\n40\n0.0\n0\nENDTAB\n0\nENDSEC\n"
        "0\nSECTION\n2\nENTITIES\n0\nLINE\n8\n0\n10\n0.0\n20\n0.0\n11\n50.0\n21\n0.0\n0\nENDSEC\n0\nEOF\n"
    )
    assert compare_dxf(dxf_r12_lt, dxf_r12_lt)[0]

    # 3) 09/step-context-and-protocol + 09/step-representation-links
    step_full = (
        "ISO-10303-21;\nHEADER;\n"
        "FILE_DESCRIPTION(('SolidCraft'),'2;1');\n"
        "FILE_NAME('p.step','2026-01-01T00:00:00',('a'),('o'),'p','s','');\n"
        "FILE_SCHEMA(('AP242_MANAGED_MODEL_BASED_3D_ENGINEERING_MIM_LF'));\n"
        "ENDSEC;\nDATA;\n"
        "#1=APPLICATION_CONTEXT('automotive design');\n"
        "#2=APPLICATION_PROTOCOL_DEFINITION('international standard','automotive_design',2014,#1);\n"
        "#3=PRODUCT_CONTEXT('',#1,'mechanical');\n"
        "#4=PRODUCT('PartA','PartA','',(#3));\n"
        "#5=PRODUCT_DEFINITION_FORMATION('','',#4);\n"
        "#6=PRODUCT_DEFINITION_CONTEXT('part definition',#1,'design');\n"
        "#7=PRODUCT_DEFINITION('design','',#5,#6);\n"
        "#8=PRODUCT_DEFINITION_SHAPE('','',#7);\n"
        "#9=(GEOMETRIC_REPRESENTATION_CONTEXT(3) GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT((#10)) GLOBAL_UNIT_ASSIGNED_CONTEXT((#11)) REPRESENTATION_CONTEXT('id','3D'));\n"
        "#10=UNCERTAINTY_MEASURE_WITH_UNIT(LENGTH_MEASURE(1.E-6),#11,'distance_accuracy_value','');\n"
        "#11=(LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.));\n"
        "#12=CARTESIAN_POINT('',(0.,0.,0.));\n"
        "#13=DIRECTION('',(0.,0.,1.));\n"
        "#14=DIRECTION('',(1.,0.,0.));\n"
        "#15=AXIS2_PLACEMENT_3D('',#12,#13,#14);\n"
        "#16=SHAPE_REPRESENTATION('',(#15),#9);\n"
        "#17=SHAPE_DEFINITION_REPRESENTATION(#8,#16);\n"
        "#18=CLOSED_SHELL('',());\n"
        "#19=MANIFOLD_SOLID_BREP('Body1',#18);\n"
        "#20=ADVANCED_BREP_SHAPE_REPRESENTATION('Body1',(#19,#15),#9);\n"
        "#21=SHAPE_REPRESENTATION_RELATIONSHIP('None','None',#16,#20);\n"
        "#22=GEOMETRIC_REPRESENTATION_CONTEXT('2D','pcurve',2);\n"
        "#23=DEFINITIONAL_REPRESENTATION('',(#12),#22);\n"
        "ENDSEC;\nEND-ISO-10303-21;\n"
    )
    p_ok = tmp_path / "full_ok.step"
    p_ok.write_text(step_full, encoding="utf-8")
    assert validate_step_file(p_ok)[0]

    # Empty APPLICATION_PROTOCOL_DEFINITION() MUST fail
    p_apd = tmp_path / "bad_apd.step"
    p_apd.write_text(step_full.replace("#2=APPLICATION_PROTOCOL_DEFINITION('international standard','automotive_design',2014,#1);", "#2=APPLICATION_PROTOCOL_DEFINITION();"), encoding="utf-8")
    assert not validate_step_file(p_apd)[0]

    # 2D context on ADVANCED_BREP_SHAPE_REPRESENTATION MUST fail (while 2D pcurve #22/#23 above passed!)
    p_2d = tmp_path / "bad_2d_brep.step"
    p_2d.write_text(step_full.replace("GEOMETRIC_REPRESENTATION_CONTEXT(3)", "GEOMETRIC_REPRESENTATION_CONTEXT(2)"), encoding="utf-8")
    assert not validate_step_file(p_2d)[0]

    # SHAPE_REPRESENTATION_RELATIONSHIP linking PRODUCT (#4) instead of SHAPE_REPRESENTATION (#16) MUST fail
    p_prod_link = tmp_path / "bad_srr_prod.step"
    p_prod_link.write_text(step_full.replace("#21=SHAPE_REPRESENTATION_RELATIONSHIP('None','None',#16,#20);", "#21=SHAPE_REPRESENTATION_RELATIONSHIP('None','None',#4,#20);"), encoding="utf-8")
    assert not validate_step_file(p_prod_link)[0]

    # SHAPE_REPRESENTATION_RELATIONSHIP with missing name/description (only 2 args) MUST fail
    p_short_srr = tmp_path / "bad_srr_short.step"
    p_short_srr.write_text(step_full.replace("#21=SHAPE_REPRESENTATION_RELATIONSHIP('None','None',#16,#20);", "#21=SHAPE_REPRESENTATION_RELATIONSHIP(#16,#20);"), encoding="utf-8")
    assert not validate_step_file(p_short_srr)[0]

    # Legitimate complex assembly REPRESENTATION_RELATIONSHIP MUST pass and preserve reachability
    p_cplx = tmp_path / "ok_cplx_srr.step"
    p_cplx.write_text(
        step_full.replace(
            "#21=SHAPE_REPRESENTATION_RELATIONSHIP('None','None',#16,#20);",
            "#24=ITEM_DEFINED_TRANSFORMATION('','',#15,#15);\n"
            "#21=(REPRESENTATION_RELATIONSHIP('','',#16,#20) REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION(#24) SHAPE_REPRESENTATION_RELATIONSHIP());",
        ),
        encoding="utf-8",
    )
    assert validate_step_file(p_cplx)[0]


def test_round48_plugin_precompile_accepts_installed_sidecar_and_rejects_log_stub(tmp_path: Path) -> None:
    # AUD-15: Compiled sidecar placed inside installed plugin dir passes; logging-only stub fails
    import subprocess as _sp

    sys.path.insert(0, str(TASK_ROOT / "scripts/harvest"))
    import gen_cases

    cases_dir = tmp_path / "cases"
    gen_cases.add_synthetic_cases(TASK_ROOT, cases_dir)
    spec = json.loads((cases_dir / "mcp_sdk_plugins/plugin_wasm_check_test_precompile/case.json").read_text(encoding="utf-8"))
    assets = tmp_path / "assets"
    plug_src = assets / "plugins/hello-box"
    plug_src.mkdir(parents=True)
    (plug_src / "plugin.json").write_text('{"id":"hello-box","version":"0.1.0"}\n', encoding="utf-8")
    (plug_src / "hello_box.wasm").write_bytes(b"\x00asm\x01\x00\x00\x00")

    def _run_with_cli(cli_script: str, name: str) -> _sp.CompletedProcess[str]:
        cli_p = tmp_path / f"cli_{name}.py"
        cli_p.write_text(cli_script, encoding="utf-8")
        cli_p.chmod(0o755)
        wd = tmp_path / f"wd_{name}"
        wd.mkdir()
        script = spec["script"].replace("{ASSETS_DIR}", str(assets))
        env = {**os.environ, "CLI": str(cli_p), "WORK_DIR": str(wd)}
        return _sp.run(["bash", "-c", script], env=env, capture_output=True, text=True, check=False)

    sidecar_cli = (
        "#!/usr/bin/env python3\n"
        "import json, os, pathlib, sys\n"
        "cmd = sys.argv[1:]\n"
        "pdir = pathlib.Path(os.environ.get('XDG_DATA_HOME', os.environ.get('HOME', '/tmp'))) / 'solidcraft' / 'plugins' / 'hello-box'\n"
        "sidecar = pdir / 'module.compiled'\n"
        "if cmd[:2] == ['plugin', 'check']:\n"
        "    print(json.dumps({'ok': True}))\n"
        "elif cmd[:2] == ['plugin', 'precompile']:\n"
        "    if sidecar.exists():\n"
        "        if sidecar.read_bytes() != b'COMPILED_MAGIC_V1':\n"
        "            sidecar.write_bytes(b'COMPILED_MAGIC_V1')\n"
        "            print('Compiled hello-box 0.1.0 into the plugin cache in 0.01 s')\n"
        "        else:\n"
        "            print('hello-box 0.1.0 already in the cache')\n"
        "    else:\n"
        "        sidecar.write_bytes(b'COMPILED_MAGIC_V1')\n"
        "        print('Compiled hello-box 0.1.0 into the plugin cache in 0.01 s')\n"
        "elif cmd[:2] == ['plugin', 'test']:\n"
        "    if sidecar.exists() and sidecar.read_bytes() != b'COMPILED_MAGIC_V1':\n"
        "        sys.exit(2)\n"
        "    print(json.dumps({'passed': 1, 'failed': 0}))\n"
    )
    res_ok = _run_with_cli(sidecar_cli, "sidecar")
    assert res_ok.returncode == 0, f"sidecar precompile rejected: {res_ok.stderr}\n{res_ok.stdout}"

    log_only_cli = (
        "#!/usr/bin/env python3\n"
        "import json, os, pathlib, sys\n"
        "cmd = sys.argv[1:]\n"
        "if cmd[:2] == ['plugin', 'check']:\n"
        "    print(json.dumps({'ok': True}))\n"
        "elif cmd[:2] == ['plugin', 'precompile']:\n"
        "    (pathlib.Path(os.environ['XDG_CACHE_HOME']) / 'precompile.log').write_text('logged\\n')\n"
        "    print('Compiled hello-box 0.1.0')\n"
        "elif cmd[:2] == ['plugin', 'test']:\n"
        "    print(json.dumps({'passed': 1, 'failed': 0}))\n"
    )
    res_log = _run_with_cli(log_only_cli, "logonly")
    assert res_log.returncode != 0, "logging-only precompile stub should fail"


def test_round49_dxf_block_record_subclasses_and_ltype_element_flags() -> None:
    # 1) 06/block_record_subclasses: BLOCK_RECORD in AC1015 requires AcDbSymbolTableRecord + AcDbBlockTableRecord
    dxf_ok = (
        "0\nSECTION\n2\nHEADER\n9\n$ACADVER\n1\nAC1015\n9\n$INSUNITS\n70\n4\n0\nENDSEC\n"
        "0\nSECTION\n2\nTABLES\n"
        "0\nTABLE\n2\nLTYPE\n5\n5\n100\nAcDbSymbolTable\n70\n2\n"
        "0\nLTYPE\n5\n14\n100\nAcDbSymbolTableRecord\n100\nAcDbLinetypeTableRecord\n2\nCONTINUOUS\n70\n0\n3\nSolid\n72\n65\n73\n0\n40\n0.0\n"
        "0\nLTYPE\n5\n15\n100\nAcDbSymbolTableRecord\n100\nAcDbLinetypeTableRecord\n2\nDASHED\n70\n0\n3\nDashed\n72\n65\n73\n2\n40\n7.5\n49\n5.0\n74\n0\n49\n-2.5\n74\n0\n"
        "0\nENDTAB\n"
        "0\nTABLE\n2\nSTYLE\n5\n3\n100\nAcDbSymbolTable\n70\n1\n"
        "0\nSTYLE\n5\n11\n100\nAcDbSymbolTableRecord\n100\nAcDbTextStyleTableRecord\n2\nSTANDARD\n70\n0\n40\n0.0\n41\n1.0\n50\n0.0\n71\n0\n3\ntxt\n"
        "0\nENDTAB\n"
        "0\nTABLE\n2\nLAYER\n5\n2\n100\nAcDbSymbolTable\n70\n1\n"
        "0\nLAYER\n5\n10\n100\nAcDbSymbolTableRecord\n100\nAcDbLayerTableRecord\n2\nOUTLINE\n70\n0\n62\n7\n6\nDASHED\n"
        "0\nENDTAB\n"
        "0\nTABLE\n2\nBLOCK_RECORD\n5\n1\n100\nAcDbSymbolTable\n70\n1\n"
        "0\nBLOCK_RECORD\n5\n1F\n100\nAcDbSymbolTableRecord\n100\nAcDbBlockTableRecord\n2\n*Model_Space\n"
        "0\nENDTAB\n"
        "0\nENDSEC\n"
        "0\nSECTION\n2\nENTITIES\n0\nLINE\n5\n30\n330\n1F\n100\nAcDbEntity\n8\nOUTLINE\n100\nAcDbLine\n10\n0.0\n20\n0.0\n11\n50.0\n21\n0.0\n0\nENDSEC\n0\nEOF\n"
    )
    assert compare_dxf(dxf_ok, dxf_ok)[0]

    # Replacing AcDbBlockTableRecord with AcDbCircle MUST fail validation
    bad_br = dxf_ok.replace("AcDbBlockTableRecord", "AcDbCircle")
    ok_br, _, info_br = compare_dxf(dxf_ok, bad_br)
    assert not ok_br and not info_br["sub_valid"]

    # Missing AcDbBlockTableRecord in AC1015 MUST fail validation
    miss_br = dxf_ok.replace("100\nAcDbBlockTableRecord\n", "")
    ok_mbr, _, info_mbr = compare_dxf(dxf_ok, miss_br)
    assert not ok_mbr and not info_mbr["sub_valid"]

    # 2) 08/dxf-ltype-element-flags: group 74=4 (embedded shape) without shape number (75) and style handle (340) MUST fail
    bad_lt74 = dxf_ok.replace("49\n5.0\n74\n0\n", "49\n5.0\n74\n4\n")
    ok_lt74, _, info_lt74 = compare_dxf(dxf_ok, bad_lt74)
    assert not ok_lt74 and not info_lt74["sub_valid"]

    # Group 74=2 (embedded text) without group 9 text string MUST fail
    bad_lt74_txt = dxf_ok.replace("49\n5.0\n74\n0\n", "49\n5.0\n74\n2\n340\n11\n")
    ok_lt2, _, info_lt2 = compare_dxf(dxf_ok, bad_lt74_txt)
    assert not ok_lt2 and not info_lt2["sub_valid"]

    # Valid embedded text element (74=2 + 9 + 340->STYLE) parses validly, matches itself, and differs from plain dash
    cplx_txt = dxf_ok.replace("49\n5.0\n74\n0\n", "49\n5.0\n74\n2\n75\n0\n340\n11\n46\n1.0\n50\n0.0\n44\n0.0\n45\n0.0\n9\nGAS\n")
    assert compare_dxf(cplx_txt, cplx_txt)[0]
    ok_diff, _, info_diff = compare_dxf(dxf_ok, cplx_txt)
    assert not ok_diff and info_diff["sub_valid"]

    # Plain dash omitting optional 74=0 matches explicit 74=0
    plain_no74 = dxf_ok.replace("74\n0\n", "")
    assert compare_dxf(dxf_ok, plain_no74)[0]


def test_round50_step_global_unit_assigned_context_validation(tmp_path: Path) -> None:
    # 09/step-global-unit-reference: GLOBAL_UNIT_ASSIGNED_CONTEXT must contain valid unit refs + unambiguous LENGTH_UNIT
    step_base = (
        "ISO-10303-21;\nHEADER;\n"
        "FILE_DESCRIPTION(('SolidCraft'),'2;1');\n"
        "FILE_NAME('p.step','2026-01-01T00:00:00',('a'),('o'),'p','s','');\n"
        "FILE_SCHEMA(('AP242_MANAGED_MODEL_BASED_3D_ENGINEERING_MIM_LF'));\n"
        "ENDSEC;\nDATA;\n"
        "#1=APPLICATION_CONTEXT('automotive design');\n"
        "#2=APPLICATION_PROTOCOL_DEFINITION('international standard','automotive_design',2014,#1);\n"
        "#3=PRODUCT_CONTEXT('',#1,'mechanical');\n"
        "#4=PRODUCT('PartA','PartA','',(#3));\n"
        "#5=(LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.));\n"
        "#6=(NAMED_UNIT(*) PLANE_ANGLE_UNIT() SI_UNIT($,.RADIAN.));\n"
        "#7=(NAMED_UNIT(*) SI_UNIT($,.STERADIAN.) SOLID_ANGLE_UNIT());\n"
        "#8=UNCERTAINTY_MEASURE_WITH_UNIT(LENGTH_MEASURE(1.E-6),#5,'distance_accuracy_value','');\n"
        "#9=(GEOMETRIC_REPRESENTATION_CONTEXT(3) GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT((#8)) GLOBAL_UNIT_ASSIGNED_CONTEXT((#5,#6,#7)) REPRESENTATION_CONTEXT('id','3D'));\n"
        "#10=PRODUCT_DEFINITION_FORMATION('','',#4);\n"
        "#11=PRODUCT_DEFINITION_CONTEXT('part definition',#1,'design');\n"
        "#12=PRODUCT_DEFINITION('design','',#10,#11);\n"
        "#13=PRODUCT_DEFINITION_SHAPE('','',#12);\n"
        "#14=CARTESIAN_POINT('',(0.,0.,0.));\n"
        "#15=DIRECTION('',(0.,0.,1.));\n"
        "#16=DIRECTION('',(1.,0.,0.));\n"
        "#17=AXIS2_PLACEMENT_3D('',#14,#15,#16);\n"
        "#18=SHAPE_REPRESENTATION('',(#17),#9);\n"
        "#19=SHAPE_DEFINITION_REPRESENTATION(#13,#18);\n"
        "#20=CLOSED_SHELL('',());\n"
        "#21=MANIFOLD_SOLID_BREP('Body1',#20);\n"
        "#22=ADVANCED_BREP_SHAPE_REPRESENTATION('Body1',(#21,#17),#9);\n"
        "#23=SHAPE_REPRESENTATION_RELATIONSHIP('None','None',#18,#22);\n"
        "ENDSEC;\nEND-ISO-10303-21;\n"
    )
    p_ok = tmp_path / "ok.step"
    p_ok.write_text(step_base, encoding="utf-8")
    assert validate_step_file(p_ok)[0]

    # Conversion-based inch LENGTH_UNIT must also pass
    step_inch = step_base.replace(
        "#5=(LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.));",
        "#50=(LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.));\n"
        "#51=DIMENSIONAL_EXPONENTS(1.,0.,0.,0.,0.,0.,0.);\n"
        "#52=LENGTH_MEASURE_WITH_UNIT(LENGTH_MEASURE(25.4),#50);\n"
        "#5=(CONVERSION_BASED_UNIT('INCH',#52) LENGTH_UNIT() NAMED_UNIT(#51));",
    )
    p_inch = tmp_path / "inch.step"
    p_inch.write_text(step_inch, encoding="utf-8")
    assert validate_step_file(p_inch)[0]

    # Replacing #5 with #1 (APPLICATION_CONTEXT) MUST fail
    p_app = tmp_path / "bad_app_unit.step"
    p_app.write_text(step_base.replace("GLOBAL_UNIT_ASSIGNED_CONTEXT((#5,#6,#7))", "GLOBAL_UNIT_ASSIGNED_CONTEXT((#1,#6,#7))"), encoding="utf-8")
    assert not validate_step_file(p_app)[0]

    # Omitting length unit (#6, #7 only) MUST fail
    p_nolen = tmp_path / "bad_no_len.step"
    p_nolen.write_text(step_base.replace("GLOBAL_UNIT_ASSIGNED_CONTEXT((#5,#6,#7))", "GLOBAL_UNIT_ASSIGNED_CONTEXT((#6,#7))"), encoding="utf-8")
    assert not validate_step_file(p_nolen)[0]

    # Replacing #8 in GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT with #1 MUST fail
    p_unc = tmp_path / "bad_unc.step"
    p_unc.write_text(step_base.replace("GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT((#8))", "GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT((#1))"), encoding="utf-8")
    assert not validate_step_file(p_unc)[0]


def test_round51_dxf_table_record_owner_and_layer_plotstyle_refs() -> None:
    # 06/sheet_layer_owner_validation & 08/dxf-table-record-owner: validate table record 330 owners & LAYER 390 plotstyle
    dxf_ok = (
        "0\nSECTION\n2\nHEADER\n9\n$ACADVER\n1\nAC1015\n9\n$INSUNITS\n70\n4\n0\nENDSEC\n"
        "0\nSECTION\n2\nTABLES\n"
        "0\nTABLE\n2\nLAYER\n5\n2F\n330\n0\n100\nAcDbSymbolTable\n70\n1\n"
        "0\nLAYER\n5\n34\n330\n2F\n100\nAcDbSymbolTableRecord\n100\nAcDbLayerTableRecord\n2\nOUTLINE\n70\n0\n62\n7\n390\n27\n"
        "0\nENDTAB\n"
        "0\nTABLE\n2\nBLOCK_RECORD\n5\n3D\n330\n0\n100\nAcDbSymbolTable\n70\n1\n"
        "0\nBLOCK_RECORD\n5\n20\n330\n3D\n100\nAcDbSymbolTableRecord\n100\nAcDbBlockTableRecord\n2\n*Model_Space\n"
        "0\nENDTAB\n"
        "0\nENDSEC\n"
        "0\nSECTION\n2\nENTITIES\n"
        "0\nLINE\n5\n40\n330\n20\n100\nAcDbEntity\n8\nOUTLINE\n100\nAcDbLine\n10\n0.0\n20\n0.0\n11\n50.0\n21\n0.0\n"
        "0\nENDSEC\n"
        "0\nSECTION\n2\nOBJECTS\n"
        "0\nACDBPLACEHOLDER\n5\n27\n330\n0\n"
        "0\nENDSEC\n0\nEOF\n"
    )
    assert compare_dxf(dxf_ok, dxf_ok)[0]

    # Consistently renumbered handles MUST still match cleanly
    dxf_renum = (
        dxf_ok.replace("5\n2F\n", "5\nA1\n")
        .replace("330\n2F\n", "330\nA1\n")
        .replace("5\n34\n", "5\nA2\n")
        .replace("5\n3D\n", "5\nB1\n")
        .replace("330\n3D\n", "330\nB1\n")
        .replace("5\n20\n", "5\nB2\n")
        .replace("330\n20\n", "330\nB2\n")
        .replace("5\n27\n", "5\nC9\n")
        .replace("390\n27\n", "390\nC9\n")
    )
    assert compare_dxf(dxf_ok, dxf_renum)[0]

    # Self-owned OUTLINE LAYER (330=34) MUST fail
    ok_sl, _, info_sl = compare_dxf(dxf_ok, dxf_ok.replace("5\n34\n330\n2F\n", "5\n34\n330\n34\n"))
    assert not ok_sl and not info_sl["sub_valid"]

    # Wrong-table owner for OUTLINE LAYER (330=3D, the BLOCK_RECORD table) MUST fail
    ok_wl, _, info_wl = compare_dxf(dxf_ok, dxf_ok.replace("5\n34\n330\n2F\n", "5\n34\n330\n3D\n"))
    assert not ok_wl and not info_wl["sub_valid"]

    # Dangling owner for OUTLINE LAYER (330=DEAD) MUST fail
    ok_dl, _, info_dl = compare_dxf(dxf_ok, dxf_ok.replace("5\n34\n330\n2F\n", "5\n34\n330\nDEAD\n"))
    assert not ok_dl and not info_dl["sub_valid"]

    # Self-owned *Model_Space BLOCK_RECORD (330=20) MUST fail
    ok_sb, _, info_sb = compare_dxf(dxf_ok, dxf_ok.replace("5\n20\n330\n3D\n", "5\n20\n330\n20\n"))
    assert not ok_sb and not info_sb["sub_valid"]

    # Non-plotstyle or dangling LAYER group 390 MUST fail
    ok_ps1, _, info_ps1 = compare_dxf(dxf_ok, dxf_ok.replace("390\n27\n", "390\n40\n"))
    assert not ok_ps1 and not info_ps1["sub_valid"]
    ok_ps2, _, info_ps2 = compare_dxf(dxf_ok, dxf_ok.replace("390\n27\n", "390\nBEEF\n"))
    assert not ok_ps2 and not info_ps2["sub_valid"]

    # Reactor group 102 containing a 330 pointer must NOT be treated as duplicate owner
    dxf_reactor = dxf_ok.replace(
        "5\n34\n330\n2F\n",
        "5\n34\n102\n{ACAD_REACTORS\n330\n27\n102\n}\n330\n2F\n",
    )
    assert compare_dxf(dxf_ok, dxf_reactor)[0]


def test_round52_dxf_duplicates_plotstyle_layout_and_step_si_uncertainty(tmp_path: Path) -> None:
    # 1) 06/duplicate-outline, 06/sheet_layer_owner_validation (390 -> DICTIONARY), 08/dxf-layout-hard-pointer (340 -> LAYOUT)
    dxf_ok = (
        "0\nSECTION\n2\nHEADER\n9\n$ACADVER\n1\nAC1015\n9\n$INSUNITS\n70\n4\n0\nENDSEC\n"
        "0\nSECTION\n2\nTABLES\n"
        "0\nTABLE\n2\nLAYER\n5\n2F\n330\n0\n100\nAcDbSymbolTable\n70\n1\n"
        "0\nLAYER\n5\n34\n330\n2F\n100\nAcDbSymbolTableRecord\n100\nAcDbLayerTableRecord\n2\nOUTLINE\n70\n0\n62\n7\n390\n27\n"
        "0\nENDTAB\n"
        "0\nTABLE\n2\nBLOCK_RECORD\n5\n3D\n330\n0\n100\nAcDbSymbolTable\n70\n2\n"
        "0\nBLOCK_RECORD\n5\n20\n330\n3D\n100\nAcDbSymbolTableRecord\n100\nAcDbBlockTableRecord\n2\n*Model_Space\n340\n24\n"
        "0\nBLOCK_RECORD\n5\n21\n330\n3D\n100\nAcDbSymbolTableRecord\n100\nAcDbBlockTableRecord\n2\n*Paper_Space\n340\n25\n"
        "0\nENDTAB\n"
        "0\nENDSEC\n"
        "0\nSECTION\n2\nENTITIES\n"
        "0\nLINE\n5\n40\n330\n20\n100\nAcDbEntity\n8\nOUTLINE\n100\nAcDbLine\n10\n0.0\n20\n0.0\n11\n50.0\n21\n0.0\n"
        "0\nENDSEC\n"
        "0\nSECTION\n2\nOBJECTS\n"
        "0\nDICTIONARY\n5\n22\n330\n0\n3\nACAD_LAYOUT\n350\n23\n3\nACAD_PLOTSTYLENAME\n350\n26\n"
        "0\nDICTIONARY\n5\n23\n330\n22\n3\nModel\n350\n24\n3\nLayout1\n350\n25\n"
        "0\nACDBDICTIONARYWDFLT\n5\n26\n330\n22\n3\nNormal\n350\n27\n340\n27\n"
        "0\nACDBPLACEHOLDER\n5\n27\n330\n26\n"
        "0\nLAYOUT\n5\n24\n330\n23\n100\nAcDbLayout\n330\n20\n"
        "0\nLAYOUT\n5\n25\n330\n23\n100\nAcDbLayout\n330\n21\n"
        "0\nENDSEC\n0\nEOF\n"
    )
    assert compare_dxf(dxf_ok, dxf_ok)[0]

    # Duplicate OUTLINE layer (either order, conflicting off color -7) MUST fail
    dup_layer_rec = "0\nLAYER\n5\n47\n330\n2F\n100\nAcDbSymbolTableRecord\n100\nAcDbLayerTableRecord\n2\noutline\n70\n0\n62\n-7\n390\n27\n"
    ok_d1, _, info_d1 = compare_dxf(dxf_ok, dxf_ok.replace("0\nLAYER\n5\n34\n", dup_layer_rec + "0\nLAYER\n5\n34\n"))
    assert not ok_d1 and not info_d1["sub_valid"]
    ok_d2, _, info_d2 = compare_dxf(dxf_ok, dxf_ok.replace("390\n27\n0\nENDTAB", "390\n27\n" + dup_layer_rec + "0\nENDTAB"))
    assert not ok_d2 and not info_d2["sub_valid"]

    # LAYER 390 pointing to ACAD_LAYOUT DICTIONARY (23) MUST fail
    ok_ps, _, info_ps = compare_dxf(dxf_ok, dxf_ok.replace("390\n27\n", "390\n23\n"))
    assert not ok_ps and not info_ps["sub_valid"]

    # BLOCK_RECORD 340 pointing to itself (20), dangling (DEAD), or swapped layout (25) MUST fail
    for bad_340 in ("20", "DEAD", "25"):
        ok_lo, _, info_lo = compare_dxf(dxf_ok, dxf_ok.replace("2\n*Model_Space\n340\n24\n", f"2\n*Model_Space\n340\n{bad_340}\n"))
        assert not ok_lo and not info_lo["sub_valid"]

    # 2) 09/step-active-unit-validation: 3-arg SI_UNIT and mismatched uncertainty measure unit rejected
    step_ok = (
        "ISO-10303-21;\nHEADER;\n"
        "FILE_DESCRIPTION(('SolidCraft'),'2;1');\n"
        "FILE_NAME('p.step','2026-01-01T00:00:00',('a'),('o'),'p','s','');\n"
        "FILE_SCHEMA(('AP242_MANAGED_MODEL_BASED_3D_ENGINEERING_MIM_LF'));\n"
        "ENDSEC;\nDATA;\n"
        "#1=APPLICATION_CONTEXT('automotive design');\n"
        "#2=APPLICATION_PROTOCOL_DEFINITION('international standard','automotive_design',2014,#1);\n"
        "#3=PRODUCT_CONTEXT('',#1,'mechanical');\n"
        "#4=PRODUCT('PartA','PartA','',(#3));\n"
        "#5=(LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.));\n"
        "#6=(NAMED_UNIT(*) PLANE_ANGLE_UNIT() SI_UNIT($,.RADIAN.));\n"
        "#7=(NAMED_UNIT(*) SI_UNIT($,.STERADIAN.) SOLID_ANGLE_UNIT());\n"
        "#8=UNCERTAINTY_MEASURE_WITH_UNIT(LENGTH_MEASURE(2.E-5),#5,'distance_accuracy_value','');\n"
        "#9=(GEOMETRIC_REPRESENTATION_CONTEXT(3) GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT((#8)) GLOBAL_UNIT_ASSIGNED_CONTEXT((#5,#6,#7)) REPRESENTATION_CONTEXT('id','3D'));\n"
        "#10=PRODUCT_DEFINITION_FORMATION('','',#4);\n"
        "#11=PRODUCT_DEFINITION_CONTEXT('part definition',#1,'design');\n"
        "#12=PRODUCT_DEFINITION('design','',#10,#11);\n"
        "#13=PRODUCT_DEFINITION_SHAPE('','',#12);\n"
        "#14=CARTESIAN_POINT('',(0.,0.,0.));\n"
        "#15=DIRECTION('',(0.,0.,1.));\n"
        "#16=DIRECTION('',(1.,0.,0.));\n"
        "#17=AXIS2_PLACEMENT_3D('',#14,#15,#16);\n"
        "#18=SHAPE_REPRESENTATION('',(#17),#9);\n"
        "#19=SHAPE_DEFINITION_REPRESENTATION(#13,#18);\n"
        "#20=CLOSED_SHELL('',());\n"
        "#21=MANIFOLD_SOLID_BREP('Body1',#20);\n"
        "#22=ADVANCED_BREP_SHAPE_REPRESENTATION('Body1',(#21,#17),#9);\n"
        "#23=SHAPE_REPRESENTATION_RELATIONSHIP('None','None',#18,#22);\n"
        "ENDSEC;\nEND-ISO-10303-21;\n"
    )
    p_si = tmp_path / "bad_si3.step"
    p_si.write_text(step_ok.replace("SI_UNIT(.MILLI.,.METRE.)", "SI_UNIT(.MILLI.,.METRE.,.METRE.)"), encoding="utf-8")
    assert not validate_step_file(p_si)[0]

    p_unc = tmp_path / "bad_unc_rad.step"
    p_unc.write_text(step_ok.replace("LENGTH_MEASURE(2.E-5),#5", "LENGTH_MEASURE(2.E-5),#6"), encoding="utf-8")
    assert not validate_step_file(p_unc)[0]


def test_round52_audit_schema_rpc_svg_and_bounded_capture(tmp_path: Path) -> None:
    from verifier.grade import _run_bounded_proc

    # AUD-02: bounded stream capture stops runaway stdout without MemoryError
    out_p = tmp_path / "out.txt"
    err_p = tmp_path / "err.txt"
    rc, timed_out, ovf, _, _ = _run_bounded_proc(
        [sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'A' * (2 * 1024 * 1024))"],
        env=dict(os.environ),
        who={},
        timeout_s=10.0,
        stdout_path=out_p,
        stderr_path=err_p,
        max_bytes=256 * 1024,
    )
    assert ovf and rc == 125 and not timed_out
    assert out_p.stat().st_size <= 256 * 1024
    assert "OUTPUT_LIMIT_EXCEEDED" in err_p.read_text(encoding="utf-8")

    # AUD-07: equivalent JSON Schema forms match; changed constraints fail
    s_ref = json.dumps({
        "jsonrpc": "2.0",
        "id": 2,
        "result": {
            "tools": [{
                "name": "solid.box",
                "inputSchema": {
                    "type": "object",
                    "properties": {"width": {"type": "number", "minimum": 1}},
                },
            }],
        },
    })
    s_equiv = json.dumps({
        "jsonrpc": "2.0",
        "id": 2,
        "result": {
            "tools": [{
                "name": "solid.box",
                "inputSchema": {
                    "$defs": {"mm": {"type": ["number"], "minimum": 1}},
                    "type": ["object"],
                    "required": [],
                    "additionalProperties": True,
                    "properties": {"width": {"allOf": [{"$ref": "#/$defs/mm"}]}},
                },
            }],
        },
    })
    s_diff = s_equiv.replace('"minimum": 1', '"minimum": 2')
    assert compare_json(s_ref, s_equiv)
    assert not compare_json(s_ref, s_diff)

    # AUD-08: pipelined JSON-RPC 2.0 responses match by exact typed ID; ordinary NDJSON stays ordered
    r3 = json.dumps({"jsonrpc": "2.0", "id": 3, "result": {"v": "find"}})
    r4 = json.dumps({"jsonrpc": "2.0", "id": 4, "result": {"v": "skill"}})
    assert compare_json_lines(f"{r3}\n{r4}\n", f"{r4}\n{r3}\n") == (True, True)
    # Wrong ID type ("3" vs 3) or duplicate IDs MUST fail
    r3_str = json.dumps({"jsonrpc": "2.0", "id": "3", "result": {"v": "find"}})
    assert compare_json_lines(f"{r3}\n{r4}\n", f"{r4}\n{r3_str}\n") == (True, False)
    assert compare_json_lines(f"{r3}\n{r4}\n", f"{r3}\n{r3}\n") == (True, False)
    # Non-RPC NDJSON keeps strict positional order
    assert compare_json_lines('{"a":1}\n{"a":2}\n', '{"a":2}\n{"a":1}\n') == (True, False)

    # AUD-09: reordered disjoint SVG strokes + redundant forward collinear vertex match; overlapping distinct colors stay ordered
    svg_a = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
        '<path fill="none" stroke="#000000" stroke-width="1" d="M10 10 L80 10"/>'
        '<path fill="none" stroke="#000000" stroke-width="1" d="M10 80 L80 80"/>'
        '</svg>'
    )
    svg_rev_collinear = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
        '<path fill="none" stroke="#000000" stroke-width="1" d="M10 80 L40 80 L80 80"/>'
        '<path fill="none" stroke="#000000" stroke-width="1" d="M10 10 L80 10"/>'
        '</svg>'
    )
    assert compare_svg(svg_a, svg_rev_collinear)[0]

    # Overlapping distinct-color fills MUST preserve paint Z-order
    svg_ov1 = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
        '<rect x="10" y="10" width="50" height="50" fill="#ff0000"/>'
        '<rect x="30" y="30" width="50" height="50" fill="#0000ff"/>'
        '</svg>'
    )
    svg_ov2 = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
        '<rect x="30" y="30" width="50" height="50" fill="#0000ff"/>'
        '<rect x="10" y="10" width="50" height="50" fill="#ff0000"/>'
        '</svg>'
    )
    assert not compare_svg(svg_ov1, svg_ov2)[0]


def test_round54_dxf_layer_singleton_conflicts(tmp_path: Path) -> None:
    # 06/layer-singleton-conflicts: conflicting duplicate 62 or 390 on one LAYER must fail in either order
    base_dxf = (
        "0\nSECTION\n2\nHEADER\n9\n$ACADVER\n1\nAC1015\n9\n$INSUNITS\n70\n4\n9\n$MEASUREMENT\n70\n1\n0\nENDSEC\n"
        "0\nSECTION\n2\nTABLES\n"
        "0\nTABLE\n2\nLAYER\n5\n2\n100\nAcDbSymbolTable\n"
        "0\nLAYER\n5\n10\n330\n2\n100\nAcDbSymbolTableRecord\n100\nAcDbLayerTableRecord\n2\nOUTLINE\n70\n0\n62\n7\n6\nCONTINUOUS\n390\n27\n"
        "0\nENDTAB\n"
        "0\nTABLE\n2\nBLOCK_RECORD\n5\n1\n100\nAcDbSymbolTable\n"
        "0\nBLOCK_RECORD\n5\n1F\n330\n1\n100\nAcDbSymbolTableRecord\n100\nAcDbBlockTableRecord\n2\n*Model_Space\n340\n22\n"
        "0\nENDTAB\n0\nENDSEC\n"
        "0\nSECTION\n2\nENTITIES\n"
        "0\nLINE\n5\n50\n330\n1F\n100\nAcDbEntity\n8\nOUTLINE\n100\nAcDbLine\n10\n0\n20\n0\n11\n10\n21\n0\n"
        "0\nENDSEC\n"
        "0\nSECTION\n2\nOBJECTS\n"
        "0\nDICTIONARY\n5\nC\n330\n0\n100\nAcDbDictionary\n3\nACAD_PLOTSTYLENAME\n350\n26\n3\nACAD_LAYOUT\n350\n23\n"
        "0\nACDBDICTIONARYWDFLT\n5\n26\n330\nC\n100\nAcDbDictionary\n3\nNormal\n350\n27\n"
        "0\nACDBPLACEHOLDER\n5\n27\n330\n26\n"
        "0\nDICTIONARY\n5\n23\n330\nC\n100\nAcDbDictionary\n3\nModel\n350\n22\n"
        "0\nLAYOUT\n5\n22\n330\n23\n100\nAcDbPlotSettings\n100\nAcDbLayout\n1\nModel\n330\n1F\n"
        "0\nENDSEC\n0\nEOF\n"
    )
    assert compare_dxf(base_dxf, base_dxf)[0]

    # Conflicting 62 (-7 before 7, and 7 before -7) MUST fail
    assert not compare_dxf(base_dxf, base_dxf.replace("62\n7\n", "62\n-7\n62\n7\n"))[0]
    assert not compare_dxf(base_dxf, base_dxf.replace("62\n7\n", "62\n7\n62\n-7\n"))[0]

    # Conflicting 390 (23 before 27, and 27 before 23) MUST fail
    assert not compare_dxf(base_dxf, base_dxf.replace("390\n27\n", "390\n23\n390\n27\n"))[0]
    assert not compare_dxf(base_dxf, base_dxf.replace("390\n27\n", "390\n27\n390\n23\n"))[0]


def test_round54_step_active_unit_validation(tmp_path: Path) -> None:
    # 09/step-active-unit-validation: malformed uncertainty measure arity, LENGTH_UNIT args, NAMED_UNIT(), duplicate unit set
    step_ok = (
        "ISO-10303-21;\nHEADER;\n"
        "FILE_DESCRIPTION(('SolidCraft'),'2;1');\n"
        "FILE_NAME('p.step','2026-01-01T00:00:00',('a'),('o'),'p','s','');\n"
        "FILE_SCHEMA(('AP242_MANAGED_MODEL_BASED_3D_ENGINEERING_MIM_LF'));\n"
        "ENDSEC;\nDATA;\n"
        "#1=APPLICATION_CONTEXT('automotive design');\n"
        "#2=APPLICATION_PROTOCOL_DEFINITION('international standard','automotive_design',2014,#1);\n"
        "#3=PRODUCT_CONTEXT('',#1,'mechanical');\n"
        "#4=PRODUCT('PartA','PartA','',(#3));\n"
        "#5=(LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.));\n"
        "#6=(NAMED_UNIT(*) PLANE_ANGLE_UNIT() SI_UNIT($,.RADIAN.));\n"
        "#7=(NAMED_UNIT(*) SI_UNIT($,.STERADIAN.) SOLID_ANGLE_UNIT());\n"
        "#8=UNCERTAINTY_MEASURE_WITH_UNIT(LENGTH_MEASURE(2.E-5),#5,'distance_accuracy_value','');\n"
        "#9=(GEOMETRIC_REPRESENTATION_CONTEXT(3) GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT((#8)) GLOBAL_UNIT_ASSIGNED_CONTEXT((#5,#6,#7)) REPRESENTATION_CONTEXT('id','3D'));\n"
        "#10=PRODUCT_DEFINITION_FORMATION('','',#4);\n"
        "#11=PRODUCT_DEFINITION_CONTEXT('part definition',#1,'design');\n"
        "#12=PRODUCT_DEFINITION('design','',#10,#11);\n"
        "#13=PRODUCT_DEFINITION_SHAPE('','',#12);\n"
        "#14=CARTESIAN_POINT('',(0.,0.,0.));\n"
        "#15=DIRECTION('',(0.,0.,1.));\n"
        "#16=DIRECTION('',(1.,0.,0.));\n"
        "#17=AXIS2_PLACEMENT_3D('',#14,#15,#16);\n"
        "#18=SHAPE_REPRESENTATION('',(#17),#9);\n"
        "#19=SHAPE_DEFINITION_REPRESENTATION(#13,#18);\n"
        "#20=CLOSED_SHELL('',());\n"
        "#21=MANIFOLD_SOLID_BREP('Body1',#20);\n"
        "#22=ADVANCED_BREP_SHAPE_REPRESENTATION('Body1',(#21,#17),#9);\n"
        "#23=SHAPE_REPRESENTATION_RELATIONSHIP('None','None',#18,#22);\n"
        "ENDSEC;\nEND-ISO-10303-21;\n"
    )
    p_ok = tmp_path / "ok.step"
    p_ok.write_text(step_ok, encoding="utf-8")
    assert validate_step_file(p_ok)[0]

    for tag, old, new in [
        ("two_vals", "LENGTH_MEASURE(2.E-5)", "LENGTH_MEASURE(2.E-5,1.0)"),
        ("len_arg", "LENGTH_UNIT()", "LENGTH_UNIT(1.0)"),
        ("named_empty", "#5=(LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.));", "#5=(LENGTH_UNIT() NAMED_UNIT() SI_UNIT(.MILLI.,.METRE.));"),
        ("dup_unit_set", "(#5,#6,#7)", "(#5,#6,#6)"),
    ]:
        p_bad = tmp_path / f"bad_{tag}.step"
        p_bad.write_text(step_ok.replace(old, new), encoding="utf-8")
        ok, why = validate_step_file(p_bad)
        assert not ok, f"expected {tag} to fail, got ok ({why})"

    # Positive control: conversion-based non-mm unit (INCH) must still pass
    step_inch = step_ok.replace(
        "#5=(LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.));",
        "#50=(LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.));\n"
        "#51=DIMENSIONAL_EXPONENTS(1.,0.,0.,0.,0.,0.,0.);\n"
        "#52=LENGTH_MEASURE_WITH_UNIT(LENGTH_MEASURE(25.4),#50);\n"
        "#5=(CONVERSION_BASED_UNIT('INCH',#52) LENGTH_UNIT() NAMED_UNIT(#51));",
    )
    p_inch = tmp_path / "inch.step"
    p_inch.write_text(step_inch, encoding="utf-8")
    assert validate_step_file(p_inch)[0]


def test_round54_aud07_and_aud15_cli_schema_and_termination(tmp_path: Path) -> None:
    # AUD-07: CLI input/output schema root singleton type array and sole allOf wrapper (without $schema)
    ref_reg = json.dumps({
        "commands": [{
            "id": "solid.box",
            "input": {
                "type": "object",
                "required": ["width"],
                "properties": {"width": {"type": "number", "minimum": 1}},
            },
            "output": {
                "type": "object",
                "properties": {"count": {"type": "integer"}},
            },
        }],
        "data_record": {"input": {"width": 10}, "output": {"count": 1}},
    })
    sub_singleton = json.dumps({
        "commands": [{
            "id": "solid.box",
            "input": {
                "type": ["object"],
                "required": ["width"],
                "properties": {"width": {"type": ["number"], "minimum": 1}},
            },
            "output": {
                "allOf": [{"type": "object", "properties": {"count": {"type": "number", "allOf": [{"type": "integer"}]}}}],
            },
        }],
        "data_record": {"input": {"width": 10}, "output": {"count": 1}},
    })
    sub_changed_rule = sub_singleton.replace('"minimum": 1', '"minimum": 2')
    sub_changed_data = sub_singleton.replace('"width": 10', '"width": 11')
    t0 = time.monotonic()
    assert compare_json(ref_reg, sub_singleton)
    assert not compare_json(ref_reg, sub_changed_rule)
    assert not compare_json(ref_reg, sub_changed_data)
    assert time.monotonic() - t0 < 2.0

    # AUD-15: intersecting number/integer, overlapping enums, and distinct sibling descriptions MUST terminate fast
    s_a = json.dumps({
        "tools": [{
            "name": "t",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "count": {"type": "integer"},
                    "mode": {"type": "string", "enum": ["a", "b"]},
                    "note": {"type": "string", "description": "outer", "allOf": [{"description": "inner"}]},
                },
            },
        }],
    })
    s_b = json.dumps({
        "tools": [{
            "name": "t",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "count": {"type": "number", "allOf": [{"type": "integer"}]},
                    "mode": {"type": "string", "enum": ["a", "b", "c"], "allOf": [{"enum": ["b", "a"]}]},
                    "note": {"type": "string", "description": "outer", "allOf": [{"description": "inner"}]},
                },
            },
        }],
    })
    t1 = time.monotonic()
    assert compare_json(s_a, s_b)
    assert time.monotonic() - t1 < 2.0


def test_round54_aud16_xvfb_openbox_uid_separation() -> None:
    # AUD-16: Openbox WM UID must be distinct from every submission worker UID, and per-compare timeout must be bounded
    from verifier import grade as g

    assert g.WM_UID not in g.SUB_WORKER_UIDS
    assert 0 < g.PER_COMPARE_TIMEOUT_S <= 120.0


def test_round54_f18_gui_cases_have_bridge_readiness_and_nonsplash_gate() -> None:
    # coverage/F18: gui_sample_control_and_search and sibling GUI cases must gate on bridge readiness + non-splash viewport
    src = (TASK_ROOT / "scripts/harvest/gen_cases.py").read_text(encoding="utf-8")
    assert "wait_bridge_ready" in src
    assert "capture_stable_editor" in src
    assert 'wait_bridge_ready "$PORT" 1' in src
    assert 'capture_stable_editor "$WORK_DIR/shot_initial.png" 25000 64' in src


def test_round55_dxf_entity_plotstyle_pointer_validation() -> None:
    # 08/entity-plotstyle-link: ENTITIES and BLOCKS group-390 hard pointers must resolve to ACAD_PLOTSTYLENAME objects
    base_dxf = (
        "0\nSECTION\n2\nHEADER\n9\n$ACADVER\n1\nAC1015\n9\n$INSUNITS\n70\n4\n9\n$MEASUREMENT\n70\n1\n0\nENDSEC\n"
        "0\nSECTION\n2\nTABLES\n"
        "0\nTABLE\n2\nLAYER\n5\n2\n100\nAcDbSymbolTable\n"
        "0\nLAYER\n5\n10\n330\n2\n100\nAcDbSymbolTableRecord\n100\nAcDbLayerTableRecord\n2\nVISIBLE\n70\n0\n62\n7\n6\nCONTINUOUS\n390\n27\n"
        "0\nENDTAB\n"
        "0\nTABLE\n2\nBLOCK_RECORD\n5\n1\n100\nAcDbSymbolTable\n"
        "0\nBLOCK_RECORD\n5\n1F\n330\n1\n100\nAcDbSymbolTableRecord\n100\nAcDbBlockTableRecord\n2\n*Model_Space\n340\n22\n"
        "0\nENDTAB\n0\nENDSEC\n"
        "0\nSECTION\n2\nENTITIES\n"
        "0\nLINE\n5\n50\n330\n1F\n100\nAcDbEntity\n8\nVISIBLE\n100\nAcDbLine\n10\n0\n20\n0\n11\n10\n21\n0\n"
        "0\nENDSEC\n"
        "0\nSECTION\n2\nOBJECTS\n"
        "0\nDICTIONARY\n5\nC\n330\n0\n100\nAcDbDictionary\n3\nACAD_PLOTSTYLENAME\n350\n26\n3\nACAD_LAYOUT\n350\n23\n"
        "0\nACDBDICTIONARYWDFLT\n5\n26\n330\nC\n100\nAcDbDictionary\n3\nNormal\n350\n27\n"
        "0\nACDBPLACEHOLDER\n5\n27\n330\n26\n"
        "0\nDICTIONARY\n5\n23\n330\nC\n100\nAcDbDictionary\n3\nModel\n350\n22\n"
        "0\nLAYOUT\n5\n22\n330\n23\n100\nAcDbPlotSettings\n100\nAcDbLayout\n1\nModel\n330\n1F\n"
        "0\nENDSEC\n0\nEOF\n"
    )
    # Valid explicit 390 -> 27 (Normal ACDBPLACEHOLDER) MUST pass
    with_valid_390 = base_dxf.replace("8\nVISIBLE\n", "8\nVISIBLE\n390\n27\n")
    assert compare_dxf(base_dxf, with_valid_390)[0]
    # Dangling 390 -> FFFFF MUST fail
    with_dangling_390 = base_dxf.replace("8\nVISIBLE\n", "8\nVISIBLE\n390\nFFFFF\n")
    assert not compare_dxf(base_dxf, with_dangling_390)[0]
    # Wrong-object 390 -> 23 (ACAD_LAYOUT dictionary) MUST fail
    with_wrong_390 = base_dxf.replace("8\nVISIBLE\n", "8\nVISIBLE\n390\n23\n")
    assert not compare_dxf(base_dxf, with_wrong_390)[0]


def test_round55_step_duplicate_si_missing_named_unit_and_bogus_measure(tmp_path: Path) -> None:
    # 09/step-active-unit-validation: duplicate SI_UNIT, missing NAMED_UNIT(*), unrecognized BOGUS_MEASURE
    step_ok = (
        "ISO-10303-21;\nHEADER;\n"
        "FILE_DESCRIPTION(('SolidCraft'),'2;1');\n"
        "FILE_NAME('p.step','2026-01-01T00:00:00',('a'),('o'),'p','s','');\n"
        "FILE_SCHEMA(('AP242_MANAGED_MODEL_BASED_3D_ENGINEERING_MIM_LF'));\n"
        "ENDSEC;\nDATA;\n"
        "#1=APPLICATION_CONTEXT('automotive design');\n"
        "#2=APPLICATION_PROTOCOL_DEFINITION('international standard','automotive_design',2014,#1);\n"
        "#3=PRODUCT_CONTEXT('',#1,'mechanical');\n"
        "#4=PRODUCT('PartA','PartA','',(#3));\n"
        "#5=(LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.));\n"
        "#6=(NAMED_UNIT(*) PLANE_ANGLE_UNIT() SI_UNIT($,.RADIAN.));\n"
        "#7=(NAMED_UNIT(*) SI_UNIT($,.STERADIAN.) SOLID_ANGLE_UNIT());\n"
        "#8=UNCERTAINTY_MEASURE_WITH_UNIT(LENGTH_MEASURE(2.E-5),#5,'distance_accuracy_value','');\n"
        "#9=(GEOMETRIC_REPRESENTATION_CONTEXT(3) GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT((#8)) GLOBAL_UNIT_ASSIGNED_CONTEXT((#5,#6,#7)) REPRESENTATION_CONTEXT('id','3D'));\n"
        "#10=PRODUCT_DEFINITION_FORMATION('','',#4);\n"
        "#11=PRODUCT_DEFINITION_CONTEXT('part definition',#1,'design');\n"
        "#12=PRODUCT_DEFINITION('design','',#10,#11);\n"
        "#13=PRODUCT_DEFINITION_SHAPE('','',#12);\n"
        "#14=CARTESIAN_POINT('',(0.,0.,0.));\n"
        "#15=DIRECTION('',(0.,0.,1.));\n"
        "#16=DIRECTION('',(1.,0.,0.));\n"
        "#17=AXIS2_PLACEMENT_3D('',#14,#15,#16);\n"
        "#18=SHAPE_REPRESENTATION('',(#17),#9);\n"
        "#19=SHAPE_DEFINITION_REPRESENTATION(#13,#18);\n"
        "#20=CLOSED_SHELL('',());\n"
        "#21=MANIFOLD_SOLID_BREP('Body1',#20);\n"
        "#22=ADVANCED_BREP_SHAPE_REPRESENTATION('Body1',(#21,#17),#9);\n"
        "#23=SHAPE_REPRESENTATION_RELATIONSHIP('None','None',#18,#22);\n"
        "ENDSEC;\nEND-ISO-10303-21;\n"
    )
    for tag, old, new in [
        ("dup_si", "SI_UNIT(.MILLI.,.METRE.));", "SI_UNIT(.MILLI.,.METRE.) SI_UNIT(.CENTI.,.METRE.));"),
        ("missing_named", "#5=(LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.));", "#5=(LENGTH_UNIT() SI_UNIT(.MILLI.,.METRE.));"),
        ("bogus_measure", "LENGTH_MEASURE(2.E-5)", "BOGUS_MEASURE(2.E-5)"),
    ]:
        p_bad = tmp_path / f"bad55_{tag}.step"
        p_bad.write_text(step_ok.replace(old, new), encoding="utf-8")
        ok, why = validate_step_file(p_bad)
        assert not ok, f"expected {tag} to fail, got ok ({why})"


def test_round55_aud07_bare_cli_schema_roots_and_aud17_dup_types() -> None:
    # AUD-07: bare {"type": "object"} and {"type": "string"} in CLI command registry/record input & output
    for root_t in ("object", "string"):
        ref_cmd = json.dumps({
            "commands": [{
                "id": "list_bodies",
                "description": "List bodies",
                "input": {"type": root_t},
                "output": {"type": root_t},
            }],
        })
        sub_arr = json.dumps({
            "commands": [{
                "id": "list_bodies",
                "description": "List bodies",
                "input": {"type": [root_t]},
                "output": {"type": [root_t]},
            }],
        })
        sub_allof = json.dumps({
            "commands": [{
                "id": "list_bodies",
                "description": "List bodies",
                "input": {"allOf": [{"type": root_t}]},
                "output": {"allOf": [{"type": root_t}]},
            }],
        })
        sub_ref = json.dumps({
            "commands": [{
                "id": "list_bodies",
                "description": "List bodies",
                "input": {"$defs": {"t": {"type": root_t}}, "$ref": "#/$defs/t"},
                "output": {"$defs": {"t": {"type": root_t}}, "$ref": "#/$defs/t"},
            }],
        })
        sub_wrong = json.dumps({
            "commands": [{
                "id": "list_bodies",
                "description": "List bodies",
                "input": {"type": "number"},
                "output": {"type": "number"},
            }],
        })
        assert compare_json(ref_cmd, sub_arr)
        assert compare_json(ref_cmd, sub_allof)
        assert compare_json(ref_cmd, sub_ref)
        assert not compare_json(ref_cmd, sub_wrong)

    # Ordinary non-command data payload with input/output stays strictly literal
    assert not compare_json(
        json.dumps({"result": "ok", "input": {"type": "object"}}),
        json.dumps({"result": "ok", "input": {"type": ["object"]}}),
    )

    # AUD-17: duplicate entries in invalid JSON Schema type arrays MUST NOT be silently repaired
    s_valid = json.dumps({"tools": [{"name": "t", "inputSchema": {"type": "object", "properties": {"x": {"type": "integer"}}}}]})
    s_dup_type = json.dumps({"tools": [{"name": "t", "inputSchema": {"type": "object", "properties": {"x": {"type": ["integer", "integer"]}}}}]})
    assert not compare_json(s_valid, s_dup_type)


def test_round56_step_typed_select_area_measure_and_conflicting_dim_units(tmp_path: Path) -> None:
    # 09/step-active-unit-validation: untyped SELECT scalar, AREA_MEASURE on length unit, conflicting dim subtypes
    step_ok = (
        "ISO-10303-21;\nHEADER;\n"
        "FILE_DESCRIPTION(('SolidCraft'),'2;1');\n"
        "FILE_NAME('p.step','2026-01-01T00:00:00',('a'),('o'),'p','s','');\n"
        "FILE_SCHEMA(('AP242_MANAGED_MODEL_BASED_3D_ENGINEERING_MIM_LF'));\n"
        "ENDSEC;\nDATA;\n"
        "#1=APPLICATION_CONTEXT('automotive design');\n"
        "#2=APPLICATION_PROTOCOL_DEFINITION('international standard','automotive_design',2014,#1);\n"
        "#3=PRODUCT_CONTEXT('',#1,'mechanical');\n"
        "#4=PRODUCT('PartA','PartA','',(#3));\n"
        "#5=(LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.));\n"
        "#6=(NAMED_UNIT(*) PLANE_ANGLE_UNIT() SI_UNIT($,.RADIAN.));\n"
        "#7=(NAMED_UNIT(*) SI_UNIT($,.STERADIAN.) SOLID_ANGLE_UNIT());\n"
        "#8=UNCERTAINTY_MEASURE_WITH_UNIT(LENGTH_MEASURE(2.E-5),#5,'distance_accuracy_value','');\n"
        "#9=(GEOMETRIC_REPRESENTATION_CONTEXT(3) GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT((#8)) GLOBAL_UNIT_ASSIGNED_CONTEXT((#5,#6,#7)) REPRESENTATION_CONTEXT('id','3D'));\n"
        "#10=PRODUCT_DEFINITION_FORMATION('','',#4);\n"
        "#11=PRODUCT_DEFINITION_CONTEXT('part definition',#1,'design');\n"
        "#12=PRODUCT_DEFINITION('design','',#10,#11);\n"
        "#13=PRODUCT_DEFINITION_SHAPE('','',#12);\n"
        "#14=CARTESIAN_POINT('',(0.,0.,0.));\n"
        "#15=DIRECTION('',(0.,0.,1.));\n"
        "#16=DIRECTION('',(1.,0.,0.));\n"
        "#17=AXIS2_PLACEMENT_3D('',#14,#15,#16);\n"
        "#18=SHAPE_REPRESENTATION('',(#17),#9);\n"
        "#19=SHAPE_DEFINITION_REPRESENTATION(#13,#18);\n"
        "#20=CLOSED_SHELL('',());\n"
        "#21=MANIFOLD_SOLID_BREP('Body1',#20);\n"
        "#22=ADVANCED_BREP_SHAPE_REPRESENTATION('Body1',(#21,#17),#9);\n"
        "#23=SHAPE_REPRESENTATION_RELATIONSHIP('None','None',#18,#22);\n"
        "ENDSEC;\nEND-ISO-10303-21;\n"
    )
    p_ok = tmp_path / "ok56.step"
    p_ok.write_text(step_ok, encoding="utf-8")
    assert validate_step_file(p_ok)[0]

    for tag, old, new in [
        ("untyped_select", "LENGTH_MEASURE(2.E-5)", "2.E-5"),
        ("area_on_mm", "LENGTH_MEASURE(2.E-5)", "AREA_MEASURE(2.E-5)"),
        ("vol_on_mm", "LENGTH_MEASURE(2.E-5)", "VOLUME_MEASURE(2.E-5)"),
        ("ratio_on_mm", "LENGTH_MEASURE(2.E-5)", "RATIO_MEASURE(2.E-5)"),
        ("conflicting_dims", "LENGTH_UNIT()", "ELECTRIC_CURRENT_UNIT() LENGTH_UNIT()"),
    ]:
        p_bad = tmp_path / f"bad56_{tag}.step"
        p_bad.write_text(step_ok.replace(old, new), encoding="utf-8")
        ok, why = validate_step_file(p_bad)
        assert not ok, f"expected {tag} to fail, got ok ({why})"

    # Positive control: alternate SI scale (METRE instead of MILLI METRE) and renumbering still pass
    p_m = tmp_path / "ok56_metre.step"
    p_m.write_text(step_ok.replace(".MILLI.,.METRE.", "$,.METRE."), encoding="utf-8")
    assert validate_step_file(p_m)[0]


def test_v15_submission_rss_guard_and_check_status_reporting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from verifier.checks import test_cases as tc_mod
    from verifier.checks import test_gui_rubric as tgr_mod
    from verifier.contracts import VerificationContext
    from verifier.grade import _run_bounded_proc

    # 1. Active child exceeding max_rss_bytes is cleanly SIGKILLed with rc=137 and MEMORY_LIMIT_EXCEEDED
    err_p = tmp_path / "oom_open.err"
    rc, timed_out, ovf, _, _ = _run_bounded_proc(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        env=dict(os.environ),
        who={},
        timeout_s=10.0,
        stderr_path=err_p,
        max_rss_bytes=1024,
        rss_fn=lambda: 4096,
    )
    assert rc == 137
    assert not timed_out and not ovf
    assert "MEMORY_LIMIT_EXCEEDED" in err_p.read_text(encoding="utf-8")

    # 2. Child that closes stdout/stderr early and then balloons memory is still caught in wait loop
    err_closed = tmp_path / "oom_closed.err"
    calls = {"n": 0}

    def _late_spike() -> int:
        calls["n"] += 1
        return 4096 if calls["n"] >= 2 else 512

    rc2, timed_out2, ovf2, _, _ = _run_bounded_proc(
        [sys.executable, "-c", "import os, time; os.close(1); os.close(2); time.sleep(30)"],
        env=dict(os.environ),
        who={},
        timeout_s=10.0,
        stderr_path=err_closed,
        max_rss_bytes=1024,
        rss_fn=_late_spike,
    )
    assert rc2 == 137
    assert not timed_out2 and not ovf2
    assert "MEMORY_LIMIT_EXCEEDED" in err_closed.read_text(encoding="utf-8")

    # 3. test_cases and test_gui_rubric report status="failed" for partial scores and "passed" for 1.0
    out_d = tmp_path / "out"
    out_d.mkdir()
    ctx = VerificationContext(
        app=tmp_path,
        data=tmp_path,
        gold=tmp_path,
        here=tmp_path,
        output=out_d,
        run=tmp_path / "run",
        uid=10001,
        workers=1,
        build_timeout=60,
        grade_timeout=60,
        cua_timeout=60,
    )
    monkeypatch.setattr(
        tc_mod,
        "grade_all",
        lambda _c: {"total_cases": 10, "deterministic": 0.0508, "family_scores": {"family/a": 0.0508}},
    )
    res_low = tc_mod.test_cases(ctx)
    assert res_low.status == "failed"
    assert res_low.metrics["deterministic"] == pytest.approx(0.0508)

    monkeypatch.setattr(
        tc_mod,
        "grade_all",
        lambda _c: {"total_cases": 10, "deterministic": 1.0, "family_scores": {"family/a": 1.0}},
    )
    res_ok = tc_mod.test_cases(ctx)
    assert res_ok.status == "passed"

    stage = tmp_path / "cua" / "cua_stage.sh"
    stage.parent.mkdir(parents=True)
    stage.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    ux_dir = out_d / "ux"
    ux_dir.mkdir()
    (ux_dir / "reward.json").write_text(json.dumps({"reward": 0.3462}), encoding="utf-8")
    g_low = tgr_mod.test_gui_rubric(ctx)
    assert g_low.status == "failed"
    assert g_low.metrics["cua"] == pytest.approx(0.3462)

    (ux_dir / "reward.json").write_text(json.dumps({"reward": 1.0}), encoding="utf-8")
    g_ok = tgr_mod.test_gui_rubric(ctx)
    assert g_ok.status == "passed"
