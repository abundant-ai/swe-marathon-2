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
        "0\nSECTION\n2\nTABLES\n0\nTABLE\n2\nLAYER\n"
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
        "0\nENDSEC\n0\nEOF\n"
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
        "0\nSECTION\n2\nTABLES\n0\nTABLE\n2\nBLOCK_RECORD\n0\nBLOCK_RECORD\n5\n20\n2\n*Model_Space\n0\nENDTAB\n0\nENDSEC\n"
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
        "#10=PRODUCT_DEFINITION_SHAPE('','',#11);\n#11=PRODUCT_DEFINITION('','','',#12);\n#12=PRODUCT_DEFINITION_CONTEXT('',#13,'');\n#13=APPLICATION_CONTEXT('');\n"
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
        "0\nSECTION\n2\nTABLES\n0\nTABLE\n2\nBLOCK_RECORD\n0\nBLOCK_RECORD\n5\n20\n2\n*Model_Space\n0\nENDTAB\n0\nENDSEC\n"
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
        "0\nSECTION\n2\nTABLES\n0\nTABLE\n2\nBLOCK_RECORD\n5\n3D\n"
        "0\nBLOCK_RECORD\n5\n20\n2\n*Model_Space\n"
        "0\nBLOCK_RECORD\n5\n21\n2\n*Paper_Space\n"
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
        "#17=PRODUCT_DEFINITION_SHAPE('','',#10);\n"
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
