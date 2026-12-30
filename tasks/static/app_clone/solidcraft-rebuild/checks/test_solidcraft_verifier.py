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
    _validate_usdz_package,
    compare_dxf,
    compare_json,
    compare_json_lines,
    compare_svg,
    compare_text,
    compare_urdf,
)
from verifier.contracts import EvaluationError
from verifier.grade import (
    _perf_score,
    _stage_case_inputs,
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
    assert not ok_bad and "invalid_geom_attr:d:unexpected_char:'@'" in why_bad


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
