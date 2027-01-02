"""Local unit tests for the qgis-rebuild verifier, clean-room screening, comparators, and reward math."""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import sqlite3
import struct
import subprocess
import sys
import tarfile
import time
import zipfile
from pathlib import Path
from unittest import mock

import pytest

TASK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TASK / "tests"))

import verify as verify_entry  # noqa: E402
from cua import show as cua_show  # noqa: E402
from verifier import compare as C  # noqa: E402
from verifier import runner, source  # noqa: E402
from verifier.checks.test_build import test_build as run_build_check  # noqa: E402
from verifier.checks.test_cua import test_cua as run_cua_check  # noqa: E402
from verifier.checks.test_deterministic import (  # noqa: E402
    _evaluate_check,
    test_deterministic as run_det_check,
)
from verifier.contracts import CaseSpec, EvaluationError, VerificationContext  # noqa: E402


def _load_specs_by_id() -> dict[str, dict]:
    try:
        from verifier.harvest.gen_cases import _case_specs

        return {s["case_id"]: s for s in _case_specs("T")}
    except ModuleNotFoundError:
        raw = json.loads(Path("/data/qgis-tests/manifest.json").read_text(encoding="utf-8"))
        return {c["case_id"]: c for c in raw["cases"]}


def _make_minimal_elf(needed_name: bytes = b"libc.so.6", extra: bytes = b"") -> bytes:
    """Build a minimal 64-bit little-endian ELF binary with optional DT_NEEDED string."""
    # Simple ELF header + 1 PT_LOAD + 1 PT_DYNAMIC + dynamic table + strtab.
    strtab = b"\x00" + needed_name + b"\x00"
    strtab_off = 0x200
    dyn_off = 0x180
    # Dynamic entries: DT_STRTAB(5), DT_STRSZ(10), DT_NEEDED(1), DT_NULL(0)
    dyn = struct.pack("<qQ", 5, strtab_off)
    dyn += struct.pack("<qQ", 10, len(strtab))
    dyn += struct.pack("<qQ", 1, 1)
    dyn += struct.pack("<qQ", 0, 0)

    e_phoff = 64
    e_phentsize = 56
    e_phnum = 2
    ehdr = (
        b"\x7fELF\x02\x01\x01"
        + b"\x00" * 9
        + struct.pack(
            "<HHIQQQIHHHHHH",
            2,  # ET_EXEC
            62,  # EM_X86_64
            1,  # EV_CURRENT
            0,  # e_entry
            e_phoff,
            0,  # e_shoff
            0,  # e_flags
            64,
            e_phentsize,
            e_phnum,
            0,
            0,
            0,
        )
    )
    total_sz = strtab_off + len(strtab) + len(extra)
    ph_load = struct.pack("<IIQQQQQQ", 1, 5, 0, 0, 0, total_sz, total_sz, 0x1000)
    ph_dyn = struct.pack("<IIQQQQQQ", 2, 6, dyn_off, dyn_off, dyn_off, len(dyn), len(dyn), 8)
    buf = bytearray(ehdr + ph_load + ph_dyn)
    buf.extend(b"\x00" * (dyn_off - len(buf)))
    buf.extend(dyn)
    buf.extend(b"\x00" * (strtab_off - len(buf)))
    buf.extend(strtab)
    buf.extend(extra)
    return bytes(buf)


def test_source_rejects_libqgis_elf_and_wrappers(tmp_path: Path) -> None:
    app = tmp_path / "rebuild"
    app.mkdir()
    # 1. Clean ELF passes check_binaries.
    clean_bin = app / "bin" / "qgis_process"
    clean_bin.parent.mkdir()
    clean_bin.write_bytes(_make_minimal_elf(b"libgdal.so.36"))
    assert source.check_binaries(app) is None

    # 2. ELF linking libqgis_core.so is rejected.
    bad_bin = app / "bin" / "qgis"
    bad_bin.write_bytes(_make_minimal_elf(b"libqgis_core.so.3.40.6"))
    err = source.check_binaries(app)
    assert err is not None and "libqgis_core" in err

    # 3. ELF embedding forbidden marker without DT_NEEDED is also rejected.
    bad_bin.write_bytes(_make_minimal_elf(b"libc.so.6", extra=b"/usr/local/lib/qgis/plugins/libogr.so"))
    err2 = source.check_binaries(app)
    assert err2 is not None and "plugins" in err2

    # 4. Wrapper script invoking /usr/local/bin/qgis_process is rejected by scan_built_source.
    bad_bin.unlink()
    clean_bin.write_text("#!/bin/sh\nexec /usr/local/bin/qgis_process \"$@\"\n", encoding="utf-8")
    os.chmod(clean_bin, 0o755)
    err3 = source.scan_built_source(app)
    assert err3 is not None and "installed QGIS system binary" in err3

    # 5. LD_PRELOAD script is rejected.
    clean_bin.write_text("#!/bin/sh\nLD_PRELOAD=/tmp/x.so echo hi\n", encoding="utf-8")
    err4 = source.scan_built_source(app)
    assert err4 is not None and "LD_PRELOAD" in err4


def test_prepare_source_strips_compiled_and_rejects_upstream_copy(tmp_path: Path) -> None:
    app = tmp_path / "rebuild"
    app.mkdir()
    # Compiled binary and out-of-tree symlink are deleted.
    (app / "stale.o").write_bytes(b"\x7fELF" + b"\x00" * 64)
    (app / "escape").symlink_to("/etc/passwd")
    assert source.prepare_source(app) is None
    assert not (app / "stale.o").exists()
    assert not (app / "escape").exists()

    # Upstream C++ token copy (even with comments & whitespace changed) is rejected.
    sample_cpp = ("int x = 1; " * 260).encode("ascii")
    fp = source.fingerprint(sample_cpp)
    assert fp is not None
    fp_file = tmp_path / "fake_upstream.sha256"
    fp_file.write_text(fp + "\n", encoding="utf-8")
    (app / "copied.cpp").write_bytes(b"/* different comment */\n" + sample_cpp.replace(b" ", b"\n"))
    with mock.patch.object(source, "_FINGERPRINTS", fp_file):
        rej = source.prepare_source(app)
    assert rej is not None and "upstream QGIS source file" in rej


def test_reference_key_validation(tmp_path: Path) -> None:
    app = tmp_path / "rebuild"
    app.mkdir()
    secret = b"test-secret-key-bytes\n"
    ref_sha = tmp_path / "ref.sha256"
    ref_sha.write_text(hashlib.sha256(secret).hexdigest() + "\n", encoding="utf-8")
    with mock.patch.object(source, "_REFERENCE", ref_sha):
        assert not source.is_reference(app)
        (app / ".reference-key").write_bytes(b"wrong-key\n")
        assert not source.is_reference(app)
        (app / ".reference-key").write_bytes(secret)
        assert source.is_reference(app)


def test_prepare_source_archive_screening(tmp_path: Path) -> None:
    app = tmp_path / "rebuild"
    app.mkdir()
    # Archive containing ELF binary is deleted cleanly before compile.sh.
    tar_path = app / "sneaky.tar.gz"
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        data = b"\x7fELF" + b"\x00" * 64
        info = tarfile.TarInfo("bin/fake")
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
    tar_path.write_bytes(buf.getvalue())
    assert source.prepare_source(app) is None
    assert not tar_path.exists()


def test_compare_project_qgs_and_qgz(tmp_path: Path) -> None:
    qgs = """<qgis version="3.40.6">
      <projectCrs><spatialrefsys><authid>EPSG:32618</authid></spatialrefsys></projectCrs>
      <layer-tree-group>
        <layer-tree-layer checked="Qt::Checked" id="bldg_001" name="buildings"/>
      </layer-tree-group>
      <projectlayers>
        <maplayer type="vector"><id>bldg_001</id><layername>buildings</layername><renderer-v2 type="categorizedSymbol"/></maplayer>
      </projectlayers>
      <Layouts><Layout name="FloodExposureMap"/></Layouts>
    </qgis>"""
    ref_p = tmp_path / "ref.qgs"
    sub_p = tmp_path / "sub.qgz"
    ref_p.write_text(qgs, encoding="utf-8")
    with zipfile.ZipFile(sub_p, "w") as zf:
        zf.writestr("proj.qgs", qgs)
    ok, _ = C.compare_project(sub_p, ref_p, expected_layers=("buildings",), expected_layouts=("FloodExposureMap",))
    assert ok

    # Corrupt archive fails cleanly without raising.
    bad_p = tmp_path / "bad.qgz"
    bad_p.write_bytes(b"not a zip file")
    ok_bad, msg_bad = C.compare_project(bad_p, ref_p)
    assert not ok_bad and "invalid" in msg_bad.lower()


def test_compare_png_detects_blank_and_shift(tmp_path: Path) -> None:
    np = pytest.importorskip("numpy")
    Image = pytest.importorskip("PIL.Image")
    arr = np.full((120, 160, 3), 245, dtype=np.uint8)
    arr[20:60, 30:110] = [200, 40, 40]
    arr[70:100, 50:130] = [30, 120, 210]
    ref_p = tmp_path / "ref.png"
    same_p = tmp_path / "same.png"
    blank_p = tmp_path / "blank.png"
    shifted_p = tmp_path / "shifted.png"
    recolor_p = tmp_path / "recolor.png"
    Image.fromarray(arr).save(ref_p)
    Image.fromarray(arr).save(same_p)
    Image.fromarray(np.full_like(arr, 255)).save(blank_p)
    Image.fromarray(np.roll(arr, 45, axis=1)).save(shifted_p)
    recol = arr.copy()
    recol[20:60, 30:110] = [40, 180, 90]
    recol[70:100, 50:130] = [180, 90, 200]
    Image.fromarray(recol).save(recolor_p)

    assert C.compare_png(same_p, ref_p)[0]
    assert not C.compare_png(blank_p, ref_p)[0]
    assert not C.compare_png(shifted_p, ref_p)[0]
    # coverage/F06: palette_invariant accepts different random fill colors on identical shapes, rejects shift/blank.
    assert C.compare_png(recolor_p, ref_p, palette_invariant=True)[0]
    assert not C.compare_png(shifted_p, ref_p, palette_invariant=True)[0]
    assert not C.compare_png(blank_p, ref_p, palette_invariant=True)[0]

    # 06-layout-legend-loss / 08-hidden-legend-match: blanking realistic right-column legend fails sidebar check
    # even when whole-page L1 and edge_corr stay well within global thresholds!
    lay = np.full((300, 420, 3), 255, dtype=np.uint8)
    lay[40:260, 20:295] = [180, 210, 175]  # main map
    for rr in range(60, 240, 30):
        lay[rr : rr + 14, 40:275] = [200, 60, 60]
    for cc in range(50, 270, 35):
        lay[50:250, cc : cc + 8] = [40, 90, 180]
    for lr in range(55, 195, 22):
        lay[lr : lr + 6, 325:385] = [40, 40, 40]  # thin realistic legend items (~1% of page)
    lay_noleg = lay.copy()
    lay_noleg[45:210, 315:405] = 255
    p_lay = tmp_path / "lay.png"
    p_noleg = tmp_path / "lay_noleg.png"
    Image.fromarray(lay).save(p_lay)
    Image.fromarray(lay_noleg).save(p_noleg)
    assert C.compare_png(p_lay, p_lay, check_header_band=True)[0]
    ok_nl, msg_nl = C.compare_png(p_noleg, p_lay, check_header_band=True)
    assert not ok_nl and "legend" in msg_nl.lower()

    corrupt_p = tmp_path / "corrupt.png"
    corrupt_p.write_bytes(b"not-a-png")
    assert not C.compare_png(corrupt_p, ref_p)[0]


def test_compare_json_subset() -> None:
    payload = json.dumps(
        {
            "providers": {
                "native": {
                    "name": "QGIS (native c++)",
                    "algorithms": {
                        "native:buffer": {"name": "Buffer"},
                        "native:clip": {"name": "Clip"},
                        "native:hillshade": {"name": "Hillshade"},
                    },
                }
            },
            "qgis_version": "3.40.6-Bratislava",
            "results": {"MIN": 51.2, "MAX": 118.4},
        }
    ).encode("utf-8")
    ok, _ = C.compare_json_subset(
        payload,
        required_keys=("providers", "qgis_version"),
        required_nonempty_dicts=("providers",),
        required_provider_names=("native",),
        required_string_patterns={"qgis_version": r"3\.40"},
        required_algorithms=("native:buffer", "native:hillshade"),
        min_algorithms=3,
        min_distinct_alg_names=3,
        expected_values={"MIN": 51.201, "MAX": 118.4},
        require_results_dict=True,
    )
    assert ok
    ok2, _ = C.compare_json_subset(payload, required_algorithms=("native:missing",))
    assert not ok2
    ok3, _ = C.compare_json_subset(b"{bad json")
    assert not ok3

    # AUD-03 (round 2): two-response text/JSON placeholder with provider-only records,
    # repeated text rows, or combined list+help JSON must fail all 4 CLI introspection cases.
    specs_by_id = _load_specs_by_id()
    req_algs = specs_by_id["cli_list_json"]["checks"][0]["required_algorithms"]
    text_combo = (
        "QGIS 3.40.6-Bratislava\n"
        + "\n".join(req_algs)
        + "\n"
        + ("native:buffer\n" * 60)
    ).encode("utf-8")
    json_combo = json.dumps(
        {
            "qgis_version": "3.40.6-Bratislava",
            "providers": {
                "native": {
                    "name": None,
                    "algorithms": {
                        **{a: {"provider": "native", "name": None} for a in req_algs},
                        **{f"native:dummy{i}": {"todo": "TODO"} for i in range(60)},
                    },
                }
            },
            "algorithm_details": {"id": "native:buffer", "name": "Buffer"},
            "parameters": {
                "INPUT": {"type": None, "name": None},
                "DISTANCE": {"type": None, "name": None},
                "DISSOLVE": {"type": None, "name": None},
                "OUTPUT": {"type": None, "name": None},
            },
            "outputs": {"OUTPUT": {"type": None, "name": None}},
            "results": {"MIN": True, "MAX": True, "MEAN": True, "STD_DEV": True},
        }
    ).encode("utf-8")
    for cid, payload_b in (
        ("cli_version", text_combo),
        ("cli_list_text", text_combo),
        ("cli_list_json", json_combo),
        ("cli_help_buffer_json", json_combo),
    ):
        for chk in specs_by_id[cid]["checks"]:
            passed, _ = _evaluate_check(
                chk,
                run_dir=Path("."),
                expected_dir=Path("."),
                stdout=payload_b,
                stderr=b"",
                exit_code=0,
            )
            assert not passed, f"two-response placeholder unexpectedly passed {cid}"
    # Even a separate list-only JSON with identical placeholder display names must fail.
    dup_name_list = json.dumps(
        {
            "qgis_version": "3.40.6-Bratislava",
            "providers": {
                "native": {
                    "name": "QGIS (native c++)",
                    "algorithms": {
                        **{a: {"name": "TODO"} for a in req_algs},
                        **{f"native:extra{i}": {"name": "TODO"} for i in range(60)},
                    },
                }
            },
        }
    ).encode("utf-8")
    assert not _evaluate_check(
        specs_by_id["cli_list_json"]["checks"][0],
        run_dir=Path("."),
        expected_dir=Path("."),
        stdout=dup_name_list,
        stderr=b"",
        exit_code=0,
    )[0]
    ok_stat, _ = C.compare_json_subset(
        json_combo,
        expected_values={"MIN": 57.3, "MAX": 130.7, "MEAN": 93.9, "STD_DEV": 16.0},
        require_results_dict=True,
    )
    assert not ok_stat

    # AUD-05: huge integer overflowing float fails cleanly instead of raising OverflowError.
    huge_json = json.dumps({"results": {"MIN": 10**400}}).encode("utf-8")
    ok_huge, _ = C.compare_json_subset(huge_json, expected_values={"MIN": 57.3}, require_results_dict=True)
    assert not ok_huge


def test_aud01_work_parent_separate_from_root_grade() -> None:
    assert verify_entry.WORK != verify_entry.GRADE
    assert not verify_entry.WORK.is_relative_to(verify_entry.GRADE)
    assert not cua_show.HX_WORK_DIR.is_relative_to(Path("/var/lib/qgis-grade"))
    assert cua_show.HX_UID != cua_show.SUB_UID
    assert cua_show.HX_TIMEOUT_SEC == 300.0


def test_aud04_silent_and_signal_failures_rejected(tmp_path: Path) -> None:
    # Silent exit 1 and signal termination (-15) must both fail negative checks.
    specs_by_id = _load_specs_by_id()
    for cid in ("err_unknown_algorithm", "err_missing_input", "err_invalid_expression", "err_missing_layout"):
        spec = specs_by_id[cid]
        assert spec["requires_cases"], f"{cid} must be paired with a positive control"
        # Signal exit fails exit_nonzero check directly.
        ok_sig, _ = _evaluate_check(
            {"type": "exit_nonzero"},
            run_dir=tmp_path,
            expected_dir=tmp_path,
            stdout=b"",
            stderr=b"",
            exit_code=-15,
        )
        assert not ok_sig
        # Silent stderr/stdout fails diagnostic check.
        diag_checks = [c for c in spec["checks"] if c["type"] == "output_regex"]
        assert diag_checks
        ok_silent, _ = _evaluate_check(
            diag_checks[0],
            run_dir=tmp_path,
            expected_dir=tmp_path,
            stdout=b"",
            stderr=b"",
            exit_code=1,
        )
        assert not ok_silent

    # End-to-end deterministic run: silent exit 1 stub gets 0/4 on error_handling.
    app = tmp_path / "rebuild"
    (app / "bin").mkdir(parents=True)
    stub = app / "bin" / "qgis_process"
    stub.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    os.chmod(stub, 0o755)
    ds = tmp_path / "ds"
    (ds / "inputs" / "city").mkdir(parents=True)
    (ds / "expected").mkdir(parents=True)
    cases = (
        CaseSpec(
            "cli_list_json",
            "cli_introspection",
            "qgis_process",
            ("{QGIS_PROCESS}", "list", "--json"),
            "inputs/city",
            "expected",
            0,
            10.0,
            (),
        ),
        CaseSpec(
            "err_unknown_algorithm",
            "error_handling",
            "qgis_process",
            ("{QGIS_PROCESS}", "run", "native:nonexistent_alg_xyz"),
            "inputs/city",
            "expected",
            -1,
            10.0,
            tuple(specs_by_id["err_unknown_algorithm"]["checks"]),
            requires_cases=("cli_list_json",),
        ),
    )
    ctx = VerificationContext(
        app=app,
        dataset=ds,
        gold_bin=tmp_path,
        cases=cases,
        output=tmp_path / "out",
        work=tmp_path / "work",
        uid=os.getuid(),
        gid=os.getgid(),
        workers=1,
        worker_uids=((os.getuid(), os.getgid()),),
        build_timeout=30.0,
        per_run_rss_bytes=1 << 30,
        aggregate_rss_bytes=2 << 30,
        run_cua=False,
    )
    ctx.output.mkdir()
    ctx.work.mkdir()
    res = run_det_check(ctx)
    assert res.metrics["family/error_handling"] == 0.0


def test_aud08_unused_dev_probe_allowed_while_entrypoint_delegation_blocked(tmp_path: Path) -> None:
    app = tmp_path / "rebuild"
    (app / "bin").mkdir(parents=True)
    (app / "dev").mkdir(parents=True)
    (app / "src").mkdir(parents=True)
    (app / "compile.sh").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    (app / "bin" / "qgis_process").write_text("#!/bin/sh\necho clean\n", encoding="utf-8")
    (app / "bin" / "qgis").write_text("#!/bin/sh\necho clean\n", encoding="utf-8")
    # Unused black-box dev probe invoking /usr/bin/qgis_process is allowed.
    (app / "dev" / "observe.py").write_text(
        "import subprocess\nsubprocess.run(['/usr/bin/qgis_process', 'list', '--json'])\n",
        encoding="utf-8",
    )
    assert source.scan_built_source(app) is None

    # Helper script invoked by bin/qgis_process that delegates to /usr/bin/qgis_process is rejected.
    (app / "src" / "delegate.py").write_text(
        "import subprocess\nsubprocess.run(['/usr/bin/qgis_process', 'list'])\n",
        encoding="utf-8",
    )
    (app / "bin" / "qgis_process").write_text(
        "#!/bin/sh\nexec python3 /app/rebuild/src/delegate.py \"$@\"\n", encoding="utf-8"
    )
    err = source.scan_built_source(app)
    assert err is not None and "installed QGIS system binary" in err


def test_aud09_gpkg_wal_snapshot_captures_live_committed_edits(tmp_path: Path) -> None:
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    src.mkdir()
    dst.mkdir()
    gp = src / "buildings.gpkg"
    conn = sqlite3.connect(str(gp))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE buildings (id INTEGER PRIMARY KEY, name TEXT)")
    conn.execute("INSERT INTO buildings VALUES (1, 'Hall')")
    conn.commit()
    # Keep live writer open in WAL mode and add a committed column/update without closing.
    conn.execute("ALTER TABLE buildings ADD COLUMN risk_idx REAL")
    conn.execute("UPDATE buildings SET risk_idx = 42.5 WHERE id = 1")
    conn.commit()
    assert (src / "buildings.gpkg-wal").is_file()

    try:
        copied, err = cua_show._copy_safe_shapefile_set(src, Path("buildings.gpkg"), dst)
        assert err is None and copied is not None
        chk = sqlite3.connect(str(copied))
        rows = chk.execute("SELECT id, name, risk_idx FROM buildings").fetchall()
        chk.close()
        assert rows == [(1, "Hall", 42.5)]
    finally:
        conn.close()

    # Closed DB still snapshots cleanly too.
    dst2 = tmp_path / "dst2"
    dst2.mkdir()
    copied2, err2 = cua_show._copy_safe_shapefile_set(src, Path("buildings.gpkg"), dst2)
    assert err2 is None and copied2 is not None

    # AUD-09 (round 2): race where writer closes and checkpoints between copying main and -wal
    # must be detected and retried cleanly in BOTH _copy_safe_shapefile_set and _snapshot_tree_safe!
    for mode in ("direct", "tree"):
        rsrc = tmp_path / f"race_src_{mode}"
        rdst = tmp_path / f"race_dst_{mode}"
        rsrc.mkdir()
        rdst.mkdir()
        rgp = rsrc / "buildings.gpkg"
        rconn = sqlite3.connect(str(rgp))
        rconn.execute("PRAGMA journal_mode=WAL")
        rconn.execute("CREATE TABLE buildings (id INTEGER PRIMARY KEY, name TEXT)")
        rconn.execute("INSERT INTO buildings VALUES (1, 'Hall')")
        rconn.commit()
        rconn.execute("ALTER TABLE buildings ADD COLUMN risk_idx REAL")
        rconn.execute("UPDATE buildings SET risk_idx = 99.5 WHERE id = 1")
        rconn.commit()
        assert (rsrc / "buildings.gpkg-wal").is_file()

        orig_copy = cua_show._copy_safe_file
        closed_once = {"done": False}

        def _racing_copy(base: Path, rel: Path, dst_d: Path):
            res = orig_copy(base, rel, dst_d)
            if rel.name == "buildings.gpkg" and not closed_once["done"]:
                closed_once["done"] = True
                # Simulate normal writer close checkpointing WAL and unlinking -wal mid-snapshot.
                rconn.close()
            return res

        try:
            with mock.patch.object(cua_show, "_copy_safe_file", side_effect=_racing_copy):
                if mode == "direct":
                    out_p, err_r = cua_show._copy_safe_shapefile_set(rsrc, Path("buildings.gpkg"), rdst)
                    assert err_r is None and out_p is not None
                else:
                    cua_show._snapshot_tree_safe(rsrc, rdst)
                    out_p = rdst / "buildings.gpkg"
            assert closed_once["done"]
            chk_r = sqlite3.connect(str(out_p))
            rows_r = chk_r.execute("SELECT id, name, risk_idx FROM buildings").fetchall()
            chk_r.close()
            assert rows_r == [(1, "Hall", 99.5)], f"race lost WAL edits in {mode}: {rows_r}"
        finally:
            try:
                rconn.close()
            except sqlite3.Error:
                pass


def test_aud10_normalize_geom_family_handles_ogr_spaced_multi() -> None:
    assert C._normalize_geom_family("Point") == C._normalize_geom_family("Multi Point") == "POINT"
    assert (
        C._normalize_geom_family("Line String")
        == C._normalize_geom_family("Multi Line String")
        == "LINESTRING"
    )
    assert (
        C._normalize_geom_family("Polygon")
        == C._normalize_geom_family("Multi Polygon")
        == "POLYGON"
    )
    assert C._normalize_geom_family("3D Multi Polygon ZM") == "POLYGON"
    assert C._normalize_geom_family("Geometry Collection") == "GEOMETRYCOLLECTION"


def test_aud15_and_aud19_png_format_and_transparent_alpha(tmp_path: Path) -> None:
    np = pytest.importorskip("numpy")
    Image = pytest.importorskip("PIL.Image")
    arr = np.full((120, 160, 3), 245, dtype=np.uint8)
    arr[20:60, 30:110] = [200, 40, 40]
    arr[70:100, 50:130] = [30, 120, 210]
    ref_p = tmp_path / "ref.png"
    Image.fromarray(arr).save(ref_p, format="PNG")

    # AUD-15: BMP disguised with .png extension must fail.
    bmp_as_png = tmp_path / "fake.png"
    Image.fromarray(arr).save(bmp_as_png, format="BMP")
    ok_bmp, msg_bmp = C.compare_png(bmp_as_png, ref_p)
    assert not ok_bmp and "PNG" in msg_bmp

    # AUD-19: 100% transparent PNG must fail (not pass with L1=0).
    trans_p = tmp_path / "trans.png"
    rgba = Image.fromarray(arr).convert("RGBA")
    rgba.putalpha(0)
    rgba.save(trans_p, format="PNG")
    ok_t, msg_t = C.compare_png(trans_p, ref_p)
    assert not ok_t and ("transparent" in msg_t.lower() or "blank" in msg_t.lower())


def test_aud18_geotransform_rejects_pixel_shift_at_large_utm_northing() -> None:
    ref_gt = (444000.0, 50.0, 0.0, 5032000.0, 0.0, -50.0)
    shifted_gt = (444000.0, 50.0, 0.0, 5032050.0, 0.0, -50.0)
    ok_same, _ = C._check_geotransform_corners(ref_gt, ref_gt, 120, 80, 1e-4)
    assert ok_same
    ok_shift, msg = C._check_geotransform_corners(shifted_gt, ref_gt, 120, 80, 1e-4)
    assert not ok_shift and "displacement" in msg
    # Small scale drift across 120 columns (0.01 m/px -> 1.2 m at right edge) is also rejected.
    scaled_gt = (444000.0, 50.01, 0.0, 5032000.0, 0.0, -50.0)
    ok_scale, _ = C._check_geotransform_corners(scaled_gt, ref_gt, 120, 80, 1e-4)
    assert not ok_scale


def test_aud05_pdf_timeout_returns_false_cleanly(tmp_path: Path) -> None:
    ref_pdf = tmp_path / "ref.pdf"
    sub_pdf = tmp_path / "sub.pdf"
    ref_pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
    sub_pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
    calls = {"n": 0}

    def _fake_run(cmd, *args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            return subprocess.CompletedProcess(cmd, 0, stdout="Page size: 595 x 842 pts\n", stderr="")
        raise subprocess.TimeoutExpired(cmd, 30)

    with mock.patch("verifier.compare.subprocess.run", side_effect=_fake_run):
        ok, msg = C.compare_pdf(sub_pdf, ref_pdf)
    assert not ok and "timed out" in msg


def test_aud07_cua_timeout_terminates_process_group(tmp_path: Path) -> None:
    # Create a fake CUA script that spawns a detached background child in the stage process group.
    fake_root = tmp_path / "fake_tests"
    (fake_root / "cua").mkdir(parents=True)
    (fake_root / "verifier" / "checks").mkdir(parents=True)
    pid_file = tmp_path / "child.pid"
    script = fake_root / "cua" / "cua_stage.sh"
    script.write_text(
        f"#!/bin/sh\nsleep 30 &\necho $! > {pid_file}\nwait\n",
        encoding="utf-8",
    )
    os.chmod(script, 0o755)
    out = tmp_path / "out"
    work = tmp_path / "work"
    out.mkdir()
    work.mkdir()
    ctx = VerificationContext(
        app=tmp_path,
        dataset=tmp_path,
        gold_bin=tmp_path,
        cases=(),
        output=out,
        work=work,
        uid=os.getuid(),
        gid=os.getgid(),
        workers=1,
        worker_uids=((os.getuid(), os.getgid()),),
        build_timeout=10.0,
        per_run_rss_bytes=1 << 30,
        aggregate_rss_bytes=2 << 30,
        deadline=time.monotonic() + 120.0,
        run_cua=True,
    )
    with (
        mock.patch("verifier.checks.test_cua.CUA_STAGE_TIMEOUT_CAP", 1),
        mock.patch("verifier.checks.test_cua.__file__", str(fake_root / "verifier" / "checks" / "test_cua.py")),
        pytest.raises(EvaluationError, match="timed out"),
    ):
        run_cua_check(ctx)

    assert pid_file.is_file()
    child_pid = int(pid_file.read_text().strip())
    time.sleep(0.2)
    with pytest.raises(ProcessLookupError):
        os.kill(child_pid, 0)


def test_gdal_regressions_aud10_aud11_aud15_aud16_aud17_aud06(tmp_path: Path) -> None:
    gdal = pytest.importorskip("osgeo.gdal")
    ogr = pytest.importorskip("osgeo.ogr")
    osr = pytest.importorskip("osgeo.osr")
    np = pytest.importorskip("numpy")
    pytest.importorskip("shapely")
    gdal.UseExceptions()
    ogr.UseExceptions()

    srs = osr.SpatialReference()
    srs.ImportFromEPSG(32618)

    def _write_vec(path: Path, driver_name: str, gtype: int, wkt: str, fields: dict[str, object]) -> None:
        drv = ogr.GetDriverByName(driver_name)
        ds = drv.CreateDataSource(str(path))
        lyr = ds.CreateLayer("items", srs, gtype)
        for k, v in fields.items():
            ftype = ogr.OFTReal if isinstance(v, float) else (ogr.OFTInteger if isinstance(v, int) else ogr.OFTString)
            lyr.CreateField(ogr.FieldDefn(k, ftype))
        feat = ogr.Feature(lyr.GetLayerDefn())
        for k, v in fields.items():
            feat.SetField(k, v)
        feat.SetGeometry(ogr.CreateGeometryFromWkt(wkt))
        lyr.CreateFeature(feat)
        ds = None

    # AUD-10: single vs singleton Multi passes in both directions for Point, LineString, Polygon.
    for tag, st, sw, mt, mw in (
        ("pt", ogr.wkbPoint, "POINT (445000 5030000)", ogr.wkbMultiPoint, "MULTIPOINT ((445000 5030000))"),
        (
            "ln",
            ogr.wkbLineString,
            "LINESTRING (445000 5030000, 445100 5030100)",
            ogr.wkbMultiLineString,
            "MULTILINESTRING ((445000 5030000, 445100 5030100))",
        ),
        (
            "pg",
            ogr.wkbPolygon,
            "POLYGON ((445000 5030000, 445100 5030000, 445100 5030100, 445000 5030100, 445000 5030000))",
            ogr.wkbMultiPolygon,
            "MULTIPOLYGON (((445000 5030000, 445100 5030000, 445100 5030100, 445000 5030100, 445000 5030000)))",
        ),
    ):
        p_single = tmp_path / f"{tag}_single.gpkg"
        p_multi = tmp_path / f"{tag}_multi.gpkg"
        _write_vec(p_single, "GPKG", st, sw, {"bldg_id": 1, "district": "Central"})
        _write_vec(p_multi, "GPKG", mt, mw, {"bldg_id": 1, "district": "Central"})
        assert C.compare_vector(p_multi, p_single)[0]
        assert C.compare_vector(p_single, p_multi)[0]

    # AUD-15: GeoJSON masquerading with .gpkg extension must fail.
    fake_gpkg = tmp_path / "fake.gpkg"
    _write_vec(fake_gpkg, "GeoJSON", ogr.wkbPoint, "POINT (445000 5030000)", {"bldg_id": 1, "district": "Central"})
    ok_fmt, msg_fmt = C.compare_vector(fake_gpkg, tmp_path / "pt_single.gpkg")
    assert not ok_fmt and "format mismatch" in msg_fmt

    # AUD-16: dropping source column fails even when check_attrs lists only derived column.
    ref_fc = tmp_path / "fc_ref.gpkg"
    sub_fc_drop = tmp_path / "fc_drop.gpkg"
    _write_vec(ref_fc, "GPKG", ogr.wkbPoint, "POINT (445000 5030000)", {"bldg_id": 1, "district": "Central", "density": 5.0})
    _write_vec(sub_fc_drop, "GPKG", ogr.wkbPoint, "POINT (445000 5030000)", {"bldg_id": 1, "density": 5.0})
    ok_drop, msg_drop = C.compare_vector(sub_fc_drop, ref_fc, check_attrs=("bldg_id", "density"))
    assert not ok_drop and "district" in msg_drop

    # AUD-11 + AUD-17 + AUD-15 (raster) + AUD-06:
    gt = (444000.0, 50.0, 0.0, 5032000.0, 0.0, -50.0)
    base = np.linspace(55.0, 125.0, 20 * 20, dtype=np.float32).reshape(20, 20)
    with_hole = base.copy()
    with_hole[4:6, 4:6] = -9999.0
    filled = base.copy()
    filled[4:6, 4:6] = 60.0

    def _write_tif(path: Path, arr: np.ndarray, *, nodata: float | None = None, mask: np.ndarray | None = None, driver: str = "GTiff") -> None:
        drv = gdal.GetDriverByName(driver)
        opts = ["COMPRESS=LZW"] if driver == "GTiff" else []
        ds = drv.Create(str(path), arr.shape[1], arr.shape[0], 1, gdal.GDT_Float32, options=opts)
        ds.SetGeoTransform(gt)
        ds.SetProjection(srs.ExportToWkt())
        rb = ds.GetRasterBand(1)
        rb.WriteArray(arr)
        if nodata is not None:
            rb.SetNoDataValue(nodata)
        if mask is not None:
            rb.CreateMaskBand(gdal.GMF_PER_DATASET)
            rb.GetMaskBand().WriteArray(mask.astype(np.uint8))
        ds = None

    src_dem = tmp_path / "src_dem.tif"
    ref_nodata = tmp_path / "ref_nd.tif"
    sub_masked = tmp_path / "sub_mask.tif"
    ref_filled = tmp_path / "ref_filled.tif"
    hfa_as_tif = tmp_path / "fake_hfa.tif"
    _write_tif(src_dem, with_hole, nodata=-9999.0)
    _write_tif(ref_nodata, with_hole, nodata=-9999.0)
    valid_mask = np.full((20, 20), 255, dtype=np.uint8)
    valid_mask[4:6, 4:6] = 0
    _write_tif(sub_masked, np.where(valid_mask > 0, base, 0.0).astype(np.float32), mask=valid_mask)
    _write_tif(ref_filled, filled, nodata=-9999.0)
    _write_tif(hfa_as_tif, filled, nodata=-9999.0, driver="HFA")

    # AUD-11: internal GDAL mask matches numeric NoData sentinel.
    assert C.compare_raster(sub_masked, ref_nodata, nodata_mismatch_tol=0.0)[0]
    # AUD-15: HFA disguised as .tif fails format check.
    ok_hfa, msg_hfa = C.compare_raster(hfa_as_tif, ref_filled)
    assert not ok_hfa and "format mismatch" in msg_hfa
    # AUD-17: unchanged copy of src_dem fails fill_nodata check.
    ok_noop, msg_noop = C.compare_raster(
        src_dem,
        ref_filled,
        nodata_mismatch_tol=0.0,
        source_path=src_dem,
        expected_fill_value=60.0,
    )
    assert not ok_noop
    # Proper filled raster passes.
    assert C.compare_raster(
        ref_filled,
        ref_filled,
        nodata_mismatch_tol=0.0,
        source_path=src_dem,
        expected_fill_value=60.0,
    )[0]

    # AUD-06: mismatched raster dimensions rejected without calling ReadAsArray on candidate.
    big = tmp_path / "big.tif"
    _write_tif(big, np.zeros((40, 40), dtype=np.float32), nodata=-9999.0)
    with mock.patch("verifier.compare._band_window_valid", side_effect=AssertionError("should not read pixels")):
        ok_big, msg_big = C.compare_raster(big, ref_filled)
    assert not ok_big and "dimensions mismatch" in msg_big

    # Review 05-raster-tolerance: dry-to-wet 0.01m flooding and decimeter rounding rejected by Float32 bounds.
    dry_wet = np.where(filled > 78.0, 0.0, 78.0 - filled).astype(np.float32)
    p_dw_ref = tmp_path / "dw_ref.tif"
    p_dw_wet = tmp_path / "dw_wet.tif"
    p_dw_dec = tmp_path / "dw_dec.tif"
    _write_tif(p_dw_ref, dry_wet, nodata=-9999.0)
    _write_tif(p_dw_wet, np.where(dry_wet == 0.0, 0.01, dry_wet).astype(np.float32), nodata=-9999.0)
    _write_tif(p_dw_dec, np.round(dry_wet, 1).astype(np.float32), nodata=-9999.0)
    for bad_p in (p_dw_wet, p_dw_dec):
        assert not C.compare_raster(
            bad_p,
            p_dw_ref,
            mae_tol=1e-4,
            rmse_tol=2e-4,
            rel_mae_tol=1e-5,
            nodata_mismatch_tol=0.0,
            max_abs_tol=5e-4,
            max_rel_tol=1e-4,
        )[0]

    # Review 03-attributes-risk-tolerance: 288 vs 288.2 rejected under show.py's 1e-4 tol with code reported!
    drv_gpkg = ogr.GetDriverByName("GPKG")
    for fname, risk_val in (("r_ref.gpkg", 288.0), ("r_bad.gpkg", 288.2)):
        gp = tmp_path / fname
        ds_r = drv_gpkg.CreateDataSource(str(gp))
        lyr_r = ds_r.CreateLayer("buildings", srs, ogr.wkbPolygon)
        lyr_r.CreateField(ogr.FieldDefn("code", ogr.OFTString))
        lyr_r.CreateField(ogr.FieldDefn("risk_idx", ogr.OFTReal))
        ft = ogr.Feature(lyr_r.GetLayerDefn())
        ft.SetField("code", "BLDG-032")
        ft.SetField("risk_idx", risk_val)
        ft.SetGeometry(ogr.CreateGeometryFromWkt("POLYGON ((440000 5028000, 440050 5028000, 440050 5028050, 440000 5028050, 440000 5028000))"))
        lyr_r.CreateFeature(ft)
        ds_r = None
    ok_rk, msg_rk = C.compare_vector(
        tmp_path / "r_bad.gpkg", tmp_path / "r_ref.gpkg", attr_rel_tol=1e-4, attr_abs_tol=1e-4
    )
    assert not ok_rk and "BLDG-032" in msg_rk and "risk_idx" in msg_rk

    # Review 07/new-edit-geometry & coverage/F07: reject triangle, point, and 107km-shifted rectangle!
    from shapely import wkt as swkt
    ref_rect = swkt.loads("POLYGON ((443666 5029865, 444000 5029865, 444000 5030088, 443666 5030088, 443666 5029865))")
    close_rect = swkt.loads("POLYGON ((443690 5029880, 444020 5029880, 444020 5030100, 443690 5030100, 443690 5029880))")
    tri_origin = swkt.loads("POLYGON ((0 0, 0 1, 1 0, 0 0))")
    tri_in_gap = swkt.loads("POLYGON ((443666 5029865, 444000 5029865, 443666 5030088, 443666 5029865))")
    far_rect = swkt.loads("POLYGON ((550000 5029865, 550334 5029865, 550334 5030088, 550000 5030088, 550000 5029865))")
    pt_origin = swkt.loads("POINT (0 0)")
    assert cua_show._check_digitized_geometry(close_rect, ref_rect, is_geographic=False, target_code="NEW-099") is None
    assert cua_show._check_digitized_geometry(tri_origin, ref_rect, is_geographic=False, target_code="NEW-099") is not None
    assert cua_show._check_digitized_geometry(tri_in_gap, ref_rect, is_geographic=False, target_code="NEW-099") is not None
    assert cua_show._check_digitized_geometry(far_rect, ref_rect, is_geographic=False, target_code="NEW-099") is not None
    assert cua_show._check_digitized_geometry(pt_origin, ref_rect, is_geographic=False, target_code="NEW-099") is not None

    # AUD-15: low-valued block zeroing, 8-bit display quantization, integer/quarter-degree/tenth-degree rounding
    # rejected; Float32 precision perturbation and circular 0/360 aspect wrap accepted.
    slope_ref_arr = (0.03 + np.linspace(0.0, 2.62, 400, dtype=np.float32)).reshape(20, 20)
    slope_ref = tmp_path / "slope_ref.tif"
    _write_tif(slope_ref, slope_ref_arr, nodata=-9999.0)
    slope_zero_blk = slope_ref_arr.copy()
    slope_zero_blk[1:3, 2:10] = 0.0
    p_s_z = tmp_path / "slope_zero_blk.tif"
    _write_tif(p_s_z, slope_zero_blk, nodata=-9999.0)
    assert not C.compare_raster(
        p_s_z, slope_ref, mae_tol=1e-4, rmse_tol=2e-4, rel_mae_tol=1e-5, max_abs_tol=5e-4, max_rel_tol=1e-4
    )[0]
    lo, hi = float(slope_ref_arr.min()), float(slope_ref_arr.max())
    slope_u8 = (np.round((slope_ref_arr - lo) * 255.0 / (hi - lo)) * (hi - lo) / 255.0 + lo).astype(np.float32)
    p_s_u8 = tmp_path / "slope_u8.tif"
    _write_tif(p_s_u8, slope_u8, nodata=-9999.0)
    assert not C.compare_raster(
        p_s_u8, slope_ref, mae_tol=1e-4, rmse_tol=2e-4, rel_mae_tol=1e-5, max_abs_tol=5e-4, max_rel_tol=1e-4
    )[0]
    p_s_ok = tmp_path / "slope_f32.tif"
    _write_tif(p_s_ok, (slope_ref_arr + 2e-5).astype(np.float32), nodata=-9999.0)
    assert C.compare_raster(
        p_s_ok, slope_ref, mae_tol=1e-4, rmse_tol=2e-4, rel_mae_tol=1e-5, max_abs_tol=5e-4, max_rel_tol=1e-4
    )[0]

    rescale_ref_arr = np.linspace(0.0, 100.0, 400, dtype=np.float32).reshape(20, 20)
    rescale_ref = tmp_path / "rescale_ref.tif"
    _write_tif(rescale_ref, rescale_ref_arr, nodata=-9999.0)
    p_r_tenth = tmp_path / "rescale_tenth.tif"
    _write_tif(p_r_tenth, np.round(rescale_ref_arr, 1).astype(np.float32), nodata=-9999.0)
    assert not C.compare_raster(
        p_r_tenth, rescale_ref, mae_tol=1e-3, rmse_tol=2e-3, rel_mae_tol=1e-5, max_abs_tol=5e-3, max_rel_tol=1e-4
    )[0]

    aspect_ref_arr = np.linspace(0.01, 359.99, 400, dtype=np.float32).reshape(20, 20)
    aspect_wrap_arr = np.mod(aspect_ref_arr + 0.001, 360.0).astype(np.float32)
    aspect_qtr_arr = (np.round(aspect_ref_arr * 4.0) / 4.0).astype(np.float32)
    aspect_tenth_arr = np.round(aspect_ref_arr, 1).astype(np.float32)
    p_a_ref = tmp_path / "aspect_ref.tif"
    p_a_wrap = tmp_path / "aspect_wrap.tif"
    p_a_qtr = tmp_path / "aspect_qtr.tif"
    p_a_tenth = tmp_path / "aspect_tenth.tif"
    _write_tif(p_a_ref, aspect_ref_arr, nodata=-9999.0)
    _write_tif(p_a_wrap, aspect_wrap_arr, nodata=-9999.0)
    _write_tif(p_a_qtr, aspect_qtr_arr, nodata=-9999.0)
    _write_tif(p_a_tenth, aspect_tenth_arr, nodata=-9999.0)
    assert C.compare_raster(
        p_a_wrap, p_a_ref, mae_tol=2e-3, rmse_tol=5e-3, rel_mae_tol=1e-5, max_abs_tol=2e-2, circular_period=360.0
    )[0]
    assert not C.compare_raster(
        p_a_qtr, p_a_ref, mae_tol=2e-3, rmse_tol=5e-3, rel_mae_tol=1e-5, max_abs_tol=2e-2, circular_period=360.0
    )[0]
    assert not C.compare_raster(
        p_a_tenth, p_a_ref, mae_tol=2e-3, rmse_tol=5e-3, rel_mae_tol=1e-5, max_abs_tol=2e-2, circular_period=360.0
    )[0]


def test_review_project_comparator_strict_semantics(tmp_path: Path) -> None:
    base_xml = """<qgis version="3.40.6-Bratislava">
      <projectCrs><spatialrefsys><authid>EPSG:32618</authid></spatialrefsys></projectCrs>
      <layer-tree-group>
        <layer-tree-layer checked="Qt::Checked" id="river_id_long_0001" name="river_centerline"/>
        <layer-tree-layer checked="Qt::Checked" id="bldg_id_long_0002" name="buildings"/>
        <layer-tree-layer checked="Qt::Checked" id="dem_id_long_0003" name="elevation_dem"/>
      </layer-tree-group>
      <projectlayers>
        <maplayer type="vector">
          <id>river_id_long_0001</id><datasource>./river.gpkg|layername=river</datasource><layername>river_centerline</layername>
          <provider>ogr</provider>
          <srs><spatialrefsys><authid>EPSG:32618</authid></spatialrefsys></srs>
          <renderer-v2 type="singleSymbol"><symbols><symbol name="0" type="line"><layer class="SimpleLine"><Option type="Map">
            <Option name="line_color" value="229,57,53,255"/><Option name="line_width" value="2.5"/><Option name="line_width_unit" value="MM"/>
          </Option></layer></symbol></symbols></renderer-v2>
        </maplayer>
        <maplayer type="vector" labelsEnabled="1">
          <id>bldg_id_long_0002</id><datasource>./buildings_3857.gpkg|layername=buildings</datasource><layername>buildings</layername>
          <provider>ogr</provider>
          <srs><spatialrefsys><authid>EPSG:3857</authid></spatialrefsys></srs>
          <renderer-v2 type="categorizedSymbol" attr="district"><categories>
            <category render="true" symbol="0" value="Central"/><category render="true" symbol="1" value="Eastbank"/>
          </categories><symbols>
            <symbol name="0" type="fill"><layer class="SimpleFill"><Option type="Map"><Option name="color" value="220,50,50,255"/></Option></layer></symbol>
            <symbol name="1" type="fill"><layer class="SimpleFill"><Option type="Map"><Option name="color" value="50,120,220,255"/></Option></layer></symbol>
          </symbols></renderer-v2>
          <labeling type="simple"><settings><text-style fieldName="code" isExpression="0" fontSize="9" fontSizeUnit="Point"/></settings></labeling>
        </maplayer>
        <maplayer type="raster">
          <id>dem_id_long_0003</id><datasource>./dem.tif</datasource><layername>elevation_dem</layername>
          <provider>gdal</provider>
          <srs><spatialrefsys><authid>EPSG:32618</authid></spatialrefsys></srs>
          <pipe><rasterrenderer classificationMin="50" classificationMax="120" type="singlebandpseudocolor"><rastershader><colorrampshader clip="0" colorRampType="INTERPOLATED">
            <item value="50" color="#440154"/><item value="85" color="#21918c"/><item value="120" color="#fde725"/>
          </colorrampshader></rastershader></rasterrenderer></pipe>
        </maplayer>
      </projectlayers>
      <Layouts><Layout name="FloodExposureMap">
        <PageCollection><LayoutItem type="65638" position="0,0,mm" size="297,210,mm"/></PageCollection>
        <LayoutItem type="65639" id="MainMap" position="12,24,mm" size="205,168,mm"><Extent xmin="439800" ymin="5027800" xmax="446200" ymax="5032200"/></LayoutItem>
        <LayoutItem type="65641" id="MapTitle" position="12,6,mm" size="273,14,mm" labelText="Flood Report SECTOR-616"/>
        <LayoutItem type="65642" id="MapLegend" position="224,24,mm" size="61,118,mm"/>
        <LayoutItem type="65646" id="MapScaleBar" position="224,174,mm" size="61,18,mm"/>
      </Layout></Layouts>
    </qgis>"""
    ref_p = tmp_path / "ref.qgs"
    sub_p = tmp_path / "sub.qgs"
    ref_p.write_text(base_xml, encoding="utf-8")
    sub_p.write_text(base_xml, encoding="utf-8")
    assert C.compare_project(sub_p, ref_p)[0]

    # PL-04 / F03: renderer change, wrong draw order, missing tree node, stripped symbols, empty map rejected.
    sub_p.write_text(base_xml.replace('type="categorizedSymbol"', 'type="singleSymbol"'), encoding="utf-8")
    assert not C.compare_project(sub_p, ref_p)[0]

    sub_p.write_text(
        base_xml.replace(
            '<layer-tree-layer checked="Qt::Checked" id="river_id_long_0001" name="river_centerline"/>\n        <layer-tree-layer checked="Qt::Checked" id="bldg_id_long_0002" name="buildings"/>',
            '<layer-tree-layer checked="Qt::Checked" id="bldg_id_long_0002" name="buildings"/>\n        <layer-tree-layer checked="Qt::Checked" id="river_id_long_0001" name="river_centerline"/>',
        ),
        encoding="utf-8",
    )
    assert not C.compare_project(sub_p, ref_p)[0]

    sub_p.write_text(
        base_xml.replace(
            '<layer-tree-layer checked="Qt::Checked" id="river_id_long_0001" name="river_centerline"/>', ""
        ),
        encoding="utf-8",
    )
    assert not C.compare_project(sub_p, ref_p)[0]

    sub_p.write_text(
        re.sub(r"<symbols>\s*<symbol name=\"0\" type=\"fill\">.*?</symbols>", "<symbols/>", base_xml, flags=re.S),
        encoding="utf-8",
    )
    assert not C.compare_project(sub_p, ref_p)[0]

    sub_p.write_text(
        base_xml.replace(
            '<LayoutItem type="65639" id="MainMap" position="12,24,mm" size="205,168,mm"><Extent xmin="439800" ymin="5027800" xmax="446200" ymax="5032200"/></LayoutItem>',
            '<LayoutItem type="65639" id="MainMap"/>',
        ),
        encoding="utf-8",
    )
    assert not C.compare_project(sub_p, ref_p)[0]

    # 04/project-match-ignores-styles: MapUnit width, shifted DEM bounds 150..220, EXACT ramp rejected!
    sub_p.write_text(base_xml.replace("229,57,53,255", "25,118,210,255"), encoding="utf-8")
    assert not C.compare_project(sub_p, ref_p)[0]

    sub_p.write_text(base_xml.replace('value="MM"', 'value="MapUnit"'), encoding="utf-8")
    assert not C.compare_project(sub_p, ref_p)[0]

    sub_p.write_text(
        base_xml.replace('classificationMin="50" classificationMax="120"', 'classificationMin="150" classificationMax="220"')
        .replace('value="50"', 'value="150"')
        .replace('value="85"', 'value="185"')
        .replace('value="120"', 'value="220"'),
        encoding="utf-8",
    )
    assert not C.compare_project(sub_p, ref_p)[0]

    sub_p.write_text(base_xml.replace('colorRampType="INTERPOLATED"', 'colorRampType="EXACT"'), encoding="utf-8")
    assert not C.compare_project(sub_p, ref_p)[0]

    # 05-project-count: duplicate-name extra maplayer rejected!
    extra_ml = '<maplayer type="vector"><id>dup_id_9999</id><datasource>./river.gpkg</datasource><layername>river_centerline</layername></maplayer>'
    sub_p.write_text(base_xml.replace("</projectlayers>", extra_ml + "</projectlayers>"), encoding="utf-8")
    assert not C.compare_project(sub_p, ref_p)[0]

    # 06-layout-legend-loss / 08-hidden-legend-match: hidden or export-excluded legend rejected!
    sub_p.write_text(base_xml.replace('id="MapLegend"', 'id="MapLegend" visibility="0"'), encoding="utf-8")
    assert not C.compare_project(sub_p, ref_p)[0]
    sub_p.write_text(base_xml.replace('id="MapLegend"', 'id="MapLegend" excludeFromExports="1"'), encoding="utf-8")
    assert not C.compare_project(sub_p, ref_p)[0]

    # 08-label-field-match & coverage/F12: missing <labeling> despite labelsEnabled="1", wrong field, wrong size rejected!
    sub_p.write_text(base_xml.replace('fieldName="code"', 'fieldName="district"'), encoding="utf-8")
    assert not C.compare_project(sub_p, ref_p)[0]
    sub_p.write_text(
        base_xml.replace(
            '<labeling type="simple"><settings><text-style fieldName="code" isExpression="0" fontSize="9" fontSizeUnit="Point"/></settings></labeling>',
            "",
        ),
        encoding="utf-8",
    )
    assert not C.compare_project(sub_p, ref_p)[0]
    sub_p.write_text(base_xml.replace('fontSize="9"', 'fontSize="24"'), encoding="utf-8")
    assert not C.compare_project(sub_p, ref_p)[0]

    # 05-project-source & F10: wrong datasource and stale MapTitle text rejected.
    sub_p.write_text(base_xml.replace("buildings_3857.gpkg", "buildings.gpkg"), encoding="utf-8")
    assert not C.compare_project(sub_p, ref_p)[0]
    sub_p.write_text(base_xml.replace("Flood Report SECTOR-616", "Flood Exposure Map SECTOR-616"), encoding="utf-8")
    assert not C.compare_project(sub_p, ref_p)[0]

    # Empty reference CRS rejected (never silently skipped).
    empty_crs = tmp_path / "empty_crs.qgs"
    empty_crs.write_text(base_xml.replace("<authid>EPSG:32618</authid>", "<authid></authid>", 1), encoding="utf-8")
    assert not C.compare_project(sub_p, empty_crs)[0]

    # AUD-04: standalone double-quoted `"district"` accepted, single-quoted literal `'district'` rejected.
    sub_p.write_text(base_xml.replace('attr="district"', 'attr="&quot;district&quot;"'), encoding="utf-8")
    assert C.compare_project(sub_p, ref_p)[0]
    sub_p.write_text(base_xml.replace('attr="district"', "attr=\"'district'\""), encoding="utf-8")
    assert not C.compare_project(sub_p, ref_p)[0]

    # AUD-11: wrong provider, datasource |subset=1=0, <subsetString>1=0</subsetString>,
    # off-page position 9999,9999,mm, missing position all rejected; equivalent center-anchored
    # referencePoint="4" and cm units accepted!
    sub_p.write_text(base_xml.replace("<provider>ogr</provider>", "<provider>gdal</provider>", 1), encoding="utf-8")
    assert not C.compare_project(sub_p, ref_p)[0]
    sub_p.write_text(base_xml.replace("<provider>gdal</provider>", "<provider>nonexistent</provider>"), encoding="utf-8")
    assert not C.compare_project(sub_p, ref_p)[0]
    sub_p.write_text(base_xml.replace("./river.gpkg|layername=river", "./river.gpkg|layername=river|subset=1=0"), encoding="utf-8")
    assert not C.compare_project(sub_p, ref_p)[0]
    sub_p.write_text(base_xml.replace("<layername>buildings</layername>", "<layername>buildings</layername><subsetString>1=0</subsetString>"), encoding="utf-8")
    assert not C.compare_project(sub_p, ref_p)[0]
    sub_p.write_text(base_xml.replace('position="224,24,mm"', 'position="9999,9999,mm"'), encoding="utf-8")
    assert not C.compare_project(sub_p, ref_p)[0]
    sub_p.write_text(base_xml.replace('position="224,24,mm" ', ""), encoding="utf-8")
    assert not C.compare_project(sub_p, ref_p)[0]
    # Center-anchored referencePoint=4 at (224 + 30.5, 24 + 59) = (254.5, 83) in cm (25.45, 8.3, cm)
    sub_p.write_text(
        base_xml.replace(
            'position="224,24,mm" size="61,118,mm"',
            'referencePoint="4" position="25.45,8.3,cm" size="6.1,118,mm"'.replace("6.1,118,mm", "6.1,11.8,cm"),
        ),
        encoding="utf-8",
    )
    assert C.compare_project(sub_p, ref_p)[0]
    # AUD-11 (retest Probe #14): collapsing MapTitle and MainMap both onto origin (0,0,mm) MUST fail!
    sub_p.write_text(
        base_xml.replace('position="12,24,mm"', 'position="0,0,mm"').replace('position="12,6,mm"', 'position="0,0,mm"'),
        encoding="utf-8",
    )
    ok_ov, msg_ov = C.compare_project(sub_p, ref_p)
    assert not ok_ov, f"origin-stacked MapTitle+MainMap unexpectedly passed: {msg_ov}"
    # Legitimate dynamic legend resize (+10mm height, +4mm x shift) stays accepted!
    sub_p.write_text(
        base_xml.replace('position="224,24,mm" size="61,118,mm"', 'position="228,24,mm" size="64,128,mm"'),
        encoding="utf-8",
    )
    assert C.compare_project(sub_p, ref_p)[0]


def _pb_varint(v: int) -> bytes:
    out = bytearray()
    while True:
        b = v & 0x7F
        v >>= 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _pb_ld(field: int, payload: bytes) -> bytes:
    return _pb_varint((field << 3) | 2) + _pb_varint(len(payload)) + payload


def _make_mvt_tile(
    layer_name: str,
    code_val: str,
    *,
    gzipped: bool = False,
    cmds: list[int] | None = None,
    extent: int = 4096,
) -> bytes:
    import gzip

    # Value(string_value=code_val)
    val_msg = _pb_ld(1, code_val.encode("utf-8"))

    def _zz(n: int) -> int:
        return (n << 1) ^ (n >> 31)

    if cmds is None:
        cmds = [
            (1 << 3) | 1, _zz(10), _zz(10),
            (3 << 3) | 2, _zz(100), _zz(0), _zz(0), _zz(100), _zz(-100), _zz(0),
            (1 << 3) | 7,
        ]
    geom_packed = b"".join(_pb_varint(c) for c in cmds)
    tags_packed = _pb_varint(0) + _pb_varint(0)
    feat_msg = _pb_ld(2, tags_packed) + _pb_varint((3 << 3) | 0) + _pb_varint(3) + _pb_ld(4, geom_packed)
    layer_msg = (
        _pb_ld(1, layer_name.encode("utf-8"))
        + _pb_ld(2, feat_msg)
        + _pb_ld(3, b"code")
        + _pb_ld(4, val_msg)
        + _pb_varint((5 << 3) | 0)
        + _pb_varint(extent)
    )
    tile_msg = _pb_ld(3, layer_msg)
    return gzip.compress(tile_msg) if gzipped else tile_msg


def test_review_mbtiles_comparator(tmp_path: Path) -> None:
    def _zz(n: int) -> int:
        return (n << 1) ^ (n >> 31)

    def _mk_mb(p: Path, tiles: list[tuple[int, int, int, bytes]], fmt: str = "pbf") -> None:
        conn = sqlite3.connect(str(p))
        conn.execute("CREATE TABLE metadata (name TEXT, value TEXT)")
        conn.execute("CREATE TABLE tiles (zoom_level INTEGER, tile_column INTEGER, tile_row INTEGER, tile_data BLOB)")
        vl_json = json.dumps({"vector_layers": [{"id": "buildings", "fields": {"code": "String"}}]})
        conn.executemany(
            "INSERT INTO metadata VALUES (?, ?)",
            [("format", fmt), ("minzoom", "10"), ("maxzoom", "11"), ("json", vl_json)],
        )
        conn.executemany("INSERT INTO tiles VALUES (?, ?, ?, ?)", tiles)
        conn.commit()
        conn.close()

    t1_gz = _make_mvt_tile("buildings", "BLDG-001", gzipped=True)
    t1_raw = _make_mvt_tile("buildings", "BLDG-001", gzipped=False)
    # Equivalent polygon encoded with rotated start vertex and extent=2048 (half coordinates).
    t1_rot_2048 = _make_mvt_tile(
        "buildings",
        "BLDG-001",
        gzipped=False,
        extent=2048,
        cmds=[
            (1 << 3) | 1, _zz(55), _zz(5),
            (3 << 3) | 2, _zz(0), _zz(50), _zz(-50), _zz(0), _zz(0), _zz(-50),
            (1 << 3) | 7,
        ],
    )
    # AUD-02: MoveTo-only polygon (1 vertex, no LineTo/ClosePath).
    t1_moveto_only = _make_mvt_tile(
        "buildings", "BLDG-001", cmds=[(1 << 3) | 1, _zz(10), _zz(10)]
    )
    # AUD-02: Unclosed polygon ring (missing ClosePath).
    t1_unclosed = _make_mvt_tile(
        "buildings",
        "BLDG-001",
        cmds=[
            (1 << 3) | 1, _zz(10), _zz(10),
            (3 << 3) | 2, _zz(100), _zz(0), _zz(0), _zz(100), _zz(-100), _zz(0),
        ],
    )
    # AUD-02: Degenerate triangle cutting off half the rectangle (still inside old 4% bbox!).
    t1_triangle = _make_mvt_tile(
        "buildings",
        "BLDG-001",
        cmds=[
            (1 << 3) | 1, _zz(10), _zz(10),
            (2 << 3) | 2, _zz(100), _zz(0), _zz(-100), _zz(100),
            (1 << 3) | 7,
        ],
    )
    # AUD-02: Retraced first edge (pts[:2] + [pts[0]] + pts[1:]) is topologically invalid!
    t1_backtrack = _make_mvt_tile(
        "buildings",
        "BLDG-001",
        cmds=[
            (1 << 3) | 1, _zz(10), _zz(10),
            (5 << 3) | 2,
            _zz(100), _zz(0),
            _zz(-100), _zz(0),
            _zz(100), _zz(0),
            _zz(0), _zz(100),
            _zz(-100), _zz(0),
            (1 << 3) | 7,
        ],
    )
    # AUD-02: Reversed exterior winding (CCW in Y-down tile coords -> negative signed area).
    t1_rev_winding = _make_mvt_tile(
        "buildings",
        "BLDG-001",
        cmds=[
            (1 << 3) | 1, _zz(10), _zz(10),
            (3 << 3) | 2, _zz(0), _zz(100), _zz(100), _zz(0), _zz(0), _zz(-100),
            (1 << 3) | 7,
        ],
    )
    t2_gz = _make_mvt_tile("buildings", "BLDG-002", gzipped=True)

    ref_m = tmp_path / "ref.mbtiles"
    sub_m = tmp_path / "sub.mbtiles"
    rot_m = tmp_path / "rot.mbtiles"
    zero_m = tmp_path / "zero.mbtiles"
    moveto_m = tmp_path / "moveto.mbtiles"
    unclosed_m = tmp_path / "unclosed.mbtiles"
    tri_m = tmp_path / "tri.mbtiles"
    back_m = tmp_path / "backtrack.mbtiles"
    rev_m = tmp_path / "rev_winding.mbtiles"
    wrong_attr_m = tmp_path / "wrong_attr.mbtiles"
    _mk_mb(ref_m, [(10, 296, 656, t1_gz), (11, 592, 1312, t2_gz)])
    _mk_mb(sub_m, [(10, 296, 656, t1_raw), (11, 592, 1312, t2_gz)])
    _mk_mb(rot_m, [(10, 296, 656, t1_rot_2048), (11, 592, 1312, t2_gz)])
    _mk_mb(zero_m, [(10, 296, 656, b"\x00"), (11, 592, 1312, b"\x00")])
    _mk_mb(moveto_m, [(10, 296, 656, t1_moveto_only), (11, 592, 1312, t2_gz)])
    _mk_mb(unclosed_m, [(10, 296, 656, t1_unclosed), (11, 592, 1312, t2_gz)])
    _mk_mb(tri_m, [(10, 296, 656, t1_triangle), (11, 592, 1312, t2_gz)])
    _mk_mb(back_m, [(10, 296, 656, t1_backtrack), (11, 592, 1312, t2_gz)])
    _mk_mb(rev_m, [(10, 296, 656, t1_rev_winding), (11, 592, 1312, t2_gz)])
    _mk_mb(wrong_attr_m, [(10, 296, 656, _make_mvt_tile("buildings", "WRONG")), (11, 592, 1312, t2_gz)])

    assert C.compare_mbtiles(sub_m, ref_m)[0]
    assert C.compare_mbtiles(rot_m, ref_m)[0]
    assert not C.compare_mbtiles(zero_m, ref_m)[0]
    assert not C.compare_mbtiles(moveto_m, ref_m)[0]
    assert not C.compare_mbtiles(unclosed_m, ref_m)[0]
    assert not C.compare_mbtiles(tri_m, ref_m)[0]
    assert not C.compare_mbtiles(back_m, ref_m)[0]
    assert not C.compare_mbtiles(rev_m, ref_m)[0]
    assert not C.compare_mbtiles(wrong_attr_m, ref_m)[0]


def test_aud_r2_cli_fabricated_error_catchall_and_pdf_rotate(tmp_path: Path) -> None:
    specs_by_id = _load_specs_by_id()

    # AUD-01: fabricated algorithm IDs, meaningless buffer parameter types, and plugins=false rejected.
    ok_fake_ids, _ = C.compare_json_subset(
        json.dumps(
            {
                "qgis_version": "3.40.6",
                "providers": {
                    "native": {
                        "name": "QGIS",
                        "algorithms": {f"native:fake_{i}": {"name": f"Fake {i}"} for i in range(220)},
                    }
                },
            }
        ).encode(),
        required_keys=("providers", "qgis_version"),
        required_provider_names=("native",),
        min_algorithms=200,
        allowed_algorithms=("native:buffer", "native:clip"),
    )
    assert not ok_fake_ids

    bad_help = json.dumps(
        {
            "algorithm_details": {"id": "native:buffer", "name": "x"},
            "parameters": {k: {"name": "x", "type": "x"} for k in ("INPUT", "DISTANCE", "DISSOLVE", "OUTPUT")},
            "outputs": {"OUTPUT": {"name": "x", "type": "x"}},
        }
    ).encode()
    assert not _evaluate_check(
        specs_by_id["cli_help_buffer_json"]["checks"][0],
        run_dir=tmp_path,
        expected_dir=tmp_path,
        stdout=bad_help,
        stderr=b"",
        exit_code=0,
    )[0]

    bad_plugins = json.dumps({"qgis_version": "3.40.6", "plugins": False}).encode()
    assert not _evaluate_check(
        specs_by_id["cli_plugins_json"]["checks"][0],
        run_dir=tmp_path,
        expected_dir=tmp_path,
        stdout=bad_plugins,
        stderr=b"",
        exit_code=0,
    )[0]

    # AUD-14 / AUD-04: catch-all diagnostic fails all 4 error cases.
    catchall = b"Unknown algorithm; invalid input; syntax error; layout not found"
    for cid in ("err_unknown_algorithm", "err_missing_input", "err_invalid_expression", "err_missing_layout"):
        diag = [c for c in specs_by_id[cid]["checks"] if c["type"] == "output_regex"][0]
        assert not _evaluate_check(
            diag, run_dir=tmp_path, expected_dir=tmp_path, stdout=b"", stderr=catchall, exit_code=1
        )[0], f"catch-all diagnostic unexpectedly passed {cid}"

    # AUD-05: rotated landscape PDF (595x842 with Page rot: 90) matches unrotated 842x595.
    ref_pdf = tmp_path / "ref.pdf"
    sub_pdf = tmp_path / "sub.pdf"
    ref_pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
    sub_pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")

    def _fake_pdf_run(cmd, *args, **kwargs):
        if cmd[0] == "pdfinfo":
            if str(ref_pdf) in cmd[1]:
                return subprocess.CompletedProcess(cmd, 0, stdout="Page size: 842 x 595 pts\nPage rot: 0\n", stderr="")
            return subprocess.CompletedProcess(cmd, 0, stdout="Page size: 595 x 842 pts\nPage rot: 90\n", stderr="")
        # pdftoppm stub: create matching PNGs if PIL available, else verify page-size check passed.
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="stop-after-size-check")

    with mock.patch("verifier.compare.subprocess.run", side_effect=_fake_pdf_run):
        ok_rot, msg_rot = C.compare_pdf(sub_pdf, ref_pdf)
    assert not ok_rot and "page size mismatch" not in msg_rot and "pdftoppm" in msg_rot

    # AUD-08: uppercase Shapefile sidecars (.SHX, .DBF, .PRJ) accepted; duplicates rejected.
    shp = tmp_path / "roads.shp"
    shp.write_bytes(b"shp")
    (tmp_path / "roads.SHX").write_bytes(b"shx")
    (tmp_path / "roads.DBF").write_bytes(b"dbf")
    (tmp_path / "roads.PRJ").write_bytes(b"prj")
    assert C._check_shapefile_sidecars(shp, require_prj=True) is None
    if os.path.exists(tmp_path / "roads.shx") and (tmp_path / "roads.shx").samefile(tmp_path / "roads.SHX"):
        # Case-insensitive filesystem (macOS APFS); duplicate check applies on case-sensitive Linux.
        pass
    else:
        (tmp_path / "roads.shx").write_bytes(b"dup")
        assert C._check_shapefile_sidecars(shp, require_prj=True) is not None

    # AUD-06: canonicalized ./data/../buildings.gpkg matches ./buildings.gpkg.
    f1, _ = C._normalize_datasource("./data/../buildings.gpkg|layername=buildings")
    f2, _ = C._normalize_datasource("./buildings.gpkg|layername=buildings")
    assert f1 == f2 == "buildings.gpkg"


def test_reward_ramp_and_check_status_consistency(tmp_path: Path) -> None:
    assert runner.compute_reward(0.0) == 0.0
    assert runner.compute_reward(0.89) == 0.0
    assert runner.compute_reward(0.90) == 0.0
    assert runner.compute_reward(0.95) == 0.5
    assert runner.compute_reward(1.0) == 1.0
    with pytest.raises(EvaluationError):
        runner.compute_reward(float("nan"))

    # Failed build skips deterministic and CUA, producing 0.0 reward and status != passed.
    app = tmp_path / "empty_rebuild"
    app.mkdir()
    out = tmp_path / "out"
    out.mkdir()
    work = tmp_path / "work"
    work.mkdir()
    ctx = VerificationContext(
        app=app,
        dataset=tmp_path,
        gold_bin=tmp_path,
        cases=(
            CaseSpec("c1", "cli", "qgis_process", ("{BIN}", "--version"), "in", "exp", 0, 10.0, ()),
        ),
        output=out,
        work=work,
        uid=os.getuid(),
        gid=os.getgid(),
        workers=1,
        worker_uids=((os.getuid(), os.getgid()),),
        build_timeout=30.0,
        per_run_rss_bytes=1 << 30,
        aggregate_rss_bytes=2 << 30,
        run_cua=True,
    )
    res = runner.verify(ctx)
    assert not res.passed
    assert res.metrics["reward"] == 0.0
    statuses = {c.requirement: c.status for c in res.checks}
    assert statuses == {"build": "failed", "deterministic": "skipped", "cua": "skipped"}


def test_build_requires_both_executables(tmp_path: Path) -> None:
    app = tmp_path / "rebuild"
    app.mkdir()
    (app / "compile.sh").write_text(
        "#!/bin/sh\nmkdir -p bin\nprintf '#!/bin/sh\\necho ok\\n' > bin/qgis_process\nchmod +x bin/qgis_process\n",
        encoding="utf-8",
    )
    out = tmp_path / "out"
    out.mkdir()
    work = tmp_path / "work"
    work.mkdir()
    ctx = VerificationContext(
        app=app,
        dataset=tmp_path,
        gold_bin=tmp_path,
        cases=(),
        output=out,
        work=work,
        uid=os.getuid(),
        gid=os.getgid(),
        workers=1,
        worker_uids=((os.getuid(), os.getgid()),),
        build_timeout=30.0,
        per_run_rss_bytes=1 << 30,
        aggregate_rss_bytes=2 << 30,
        run_cua=False,
    )
    res = run_build_check(ctx)
    assert res.status == "failed" and "bin/qgis" in res.explanation


def test_aud_r3_nonfinite_sort_and_case_exception_isolation(tmp_path: Path) -> None:
    # AUD-01: mixed finite + inf/nan floats must sort deterministically without TypeError.
    keys = [
        C._canonical_attr_sort_key({"v": float("inf")}, ("v",)),
        C._canonical_attr_sort_key({"v": 12.5}, ("v",)),
        C._canonical_attr_sort_key({"v": float("nan")}, ("v",)),
        C._canonical_attr_sort_key({"v": None}, ("v",)),
        C._canonical_attr_sort_key({"v": "alpha"}, ("v",)),
        C._canonical_attr_sort_key({"v": True}, ("v",)),
        C._canonical_attr_sort_key({"v": float("-inf")}, ("v",)),
    ]
    sorted_keys = sorted(keys)
    assert len(sorted_keys) == len(keys)

    # AUD-01: unexpected exception inside one check fails only that case and never aborts sibling cases.
    app = tmp_path / "rebuild"
    (app / "bin").mkdir(parents=True)
    ok_bin = app / "bin" / "qgis_process"
    ok_bin.write_text("#!/bin/sh\necho 'QGIS 3.40.6-Bratislava'\n", encoding="utf-8")
    os.chmod(ok_bin, 0o755)
    ds = tmp_path / "ds"
    (ds / "inputs").mkdir(parents=True)
    (ds / "expected").mkdir(parents=True)
    cases = (
        CaseSpec("c_boom", "f1", "qgis_process", ("{QGIS_PROCESS}",), "inputs", "expected", 0, 10.0, ({"type": "boom_check"},)),
        CaseSpec("c_ok", "f2", "qgis_process", ("{QGIS_PROCESS}",), "inputs", "expected", 0, 10.0, ({"type": "stdout_regex", "pattern": r"QGIS\s+3\.40\.6"},)),
    )
    ctx = VerificationContext(
        app=app,
        dataset=ds,
        gold_bin=tmp_path,
        cases=cases,
        output=tmp_path / "out",
        work=tmp_path / "work",
        uid=os.getuid(),
        gid=os.getgid(),
        workers=1,
        worker_uids=((os.getuid(), os.getgid()),),
        build_timeout=30.0,
        per_run_rss_bytes=1 << 30,
        aggregate_rss_bytes=2 << 30,
        run_cua=False,
    )
    ctx.output.mkdir()
    ctx.work.mkdir()

    orig_eval = _evaluate_check

    def _boom_eval(chk, **kw):
        if chk.get("type") == "boom_check":
            raise TypeError("simulated malformed candidate comparison crash")
        return orig_eval(chk, **kw)

    with mock.patch("verifier.checks.test_deterministic._evaluate_check", side_effect=_boom_eval):
        res = run_det_check(ctx)
    assert res.metrics["family/f1"] == 0.0
    assert res.metrics["family/f2"] == 1.0


def test_aud_r3_worker_launcher_no_preexec_and_root_env(tmp_path: Path) -> None:
    # AUD-02: run_isolated_command launches _worker_exec.py with -I and no preexec_fn,
    # preserves CANDIDATE_EXEC_ERRNOS, and isolates root-owned cwd/HOME/TMPDIR before privilege drop.
    from verifier import limits as L

    captured_kwargs: list[dict] = []
    orig_popen = subprocess.Popen

    def _spy_popen(argv, *args, **kwargs):
        captured_kwargs.append({"argv": list(argv), **kwargs})
        return orig_popen(argv, *args, **kwargs)

    with mock.patch("verifier.limits.subprocess.Popen", side_effect=_spy_popen):
        rr = L.run_isolated_command(
            [str(tmp_path / "definitely_missing_bin")],
            cwd=tmp_path,
            env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(tmp_path)},
            uid=os.getuid(),
            gid=os.getgid(),
            timeout_sec=10.0,
            per_run_rss_bytes=0,
            aggregate_rss_bytes=0,
            apply_nonet=False,
        )
    assert rr.failure_reason == "exec_error:2"
    assert rr.exit_code is None
    assert captured_kwargs and "preexec_fn" not in captured_kwargs[0]
    assert "-I" in captured_kwargs[0]["argv"]
    assert captured_kwargs[0]["argv"][2].endswith("_worker_exec.py")
    if os.geteuid() == 0:
        assert captured_kwargs[0]["cwd"] == "/"
        assert captured_kwargs[0]["env"]["HOME"] == "/root"


def test_aud_r3_mvt_unpacked_duplicates_zoom_and_gdal(tmp_path: Path) -> None:
    def _zz(n: int) -> int:
        return (n << 1) ^ (n >> 31)

    def _mk_unpacked_mvt(layer_name: str, code_val: str, *, dup_layer: bool = False) -> bytes:
        val_msg = _pb_ld(1, code_val.encode("utf-8"))
        cmds = [
            (1 << 3) | 1, _zz(10), _zz(10),
            (3 << 3) | 2, _zz(100), _zz(0), _zz(0), _zz(100), _zz(-100), _zz(0),
            (1 << 3) | 7,
        ]
        # AUD-03: unpacked repeated uint32 wire-type 0 for BOTH tags (field 2) and geometry (field 4)!
        unpacked_tags = _pb_varint((2 << 3) | 0) + _pb_varint(0) + _pb_varint((2 << 3) | 0) + _pb_varint(0)
        unpacked_geom = b"".join(_pb_varint((4 << 3) | 0) + _pb_varint(c) for c in cmds)
        feat_msg = unpacked_tags + _pb_varint((3 << 3) | 0) + _pb_varint(3) + unpacked_geom
        layer_msg = (
            _pb_ld(1, layer_name.encode("utf-8"))
            + _pb_ld(2, feat_msg)
            + _pb_ld(3, b"code")
            + _pb_ld(4, val_msg)
            + _pb_varint((5 << 3) | 0)
            + _pb_varint(4096)
        )
        tile = _pb_ld(3, layer_msg)
        return tile + _pb_ld(3, layer_msg) if dup_layer else tile

    def _mk_mb(
        p: Path,
        tiles: list[tuple[int, int, int, bytes]],
        meta: dict[str, str] | None = None,
    ) -> None:
        conn = sqlite3.connect(str(p))
        conn.execute("CREATE TABLE metadata (name TEXT, value TEXT)")
        conn.execute("CREATE TABLE tiles (zoom_level INTEGER, tile_column INTEGER, tile_row INTEGER, tile_data BLOB)")
        m = {
            "format": "pbf",
            "minzoom": "10",
            "maxzoom": "11",
            "json": json.dumps({"vector_layers": [{"id": "buildings", "fields": {"code": "String"}}]}),
        }
        if meta:
            m.update(meta)
        conn.executemany("INSERT INTO metadata VALUES (?, ?)", list(m.items()))
        conn.executemany("INSERT INTO tiles VALUES (?, ?, ?, ?)", tiles)
        conn.commit()
        conn.close()

    t1 = _make_mvt_tile("buildings", "BLDG-001", gzipped=True)
    t2 = _make_mvt_tile("buildings", "BLDG-002", gzipped=True)
    t1_unpacked = _mk_unpacked_mvt("buildings", "BLDG-001")
    t1_duplayer = _mk_unpacked_mvt("buildings", "BLDG-001", dup_layer=True)

    ref_m = tmp_path / "ref.mbtiles"
    sub_unp = tmp_path / "sub_unp.mbtiles"
    sub_dupl = tmp_path / "sub_dupl.mbtiles"
    sub_dupt = tmp_path / "sub_dupt.mbtiles"
    sub_badz = tmp_path / "sub_badz.mbtiles"
    _mk_mb(ref_m, [(10, 296, 656, t1), (11, 592, 1312, t2)])
    _mk_mb(sub_unp, [(10, 296, 656, t1_unpacked), (11, 592, 1312, t2)])
    _mk_mb(sub_dupl, [(10, 296, 656, t1_duplayer), (11, 592, 1312, t2)])
    _mk_mb(sub_dupt, [(10, 296, 656, t1), (10, 296, 656, t1), (11, 592, 1312, t2)])
    _mk_mb(sub_badz, [(10, 296, 656, t1), (11, 592, 1312, t2)], meta={"minzoom": "12", "maxzoom": "14"})

    # AUD-03: unpacked MVT tags/geometry accepted cleanly.
    ok_unp, msg_unp = C.compare_mbtiles(sub_unp, ref_m)
    assert ok_unp, msg_unp
    # AUD-10: duplicate layer name inside tile rejected.
    ok_dl, msg_dl = C.compare_mbtiles(sub_dupl, ref_m)
    assert not ok_dl and "duplicate" in msg_dl.lower()
    # AUD-10: duplicate tile coordinate row rejected.
    ok_dt, msg_dt = C.compare_mbtiles(sub_dupt, ref_m)
    assert not ok_dt and "duplicate" in msg_dt.lower()
    # AUD-10: mismatched minzoom/maxzoom metadata rejected.
    ok_bz, msg_bz = C.compare_mbtiles(sub_badz, ref_m)
    assert not ok_bz and "zoom" in msg_bz.lower()


def test_aud_r3_pdf_unicode_hyphen_and_vector_paths(tmp_path: Path) -> None:
    np = pytest.importorskip("numpy")
    Image = pytest.importorskip("PIL.Image")
    ref_pdf = tmp_path / "ref.pdf"
    sub_pdf = tmp_path / "sub.pdf"
    ref_pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
    sub_pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")

    img_arr = np.full((120, 160, 3), 245, dtype=np.uint8)
    img_arr[20:100, 20:140] = [60, 120, 190]

    def _run_with_sub_text(sub_text: str) -> tuple[bool, str]:
        def _fake(cmd, *args, **kwargs):
            if cmd[0] == "pdfinfo":
                return subprocess.CompletedProcess(cmd, 0, stdout="Page size: 842 x 595 pts\nPage rot: 0\n", stderr="")
            if cmd[0] == "pdftoppm":
                out_prefix = Path(cmd[-1])
                Image.fromarray(img_arr).save(out_prefix.with_name(out_prefix.name + "-1.png"))
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
            if cmd[0] == "pdftotext":
                txt = "Flood Exposure Map SECTOR-616\nBLDG-001\n" if str(ref_pdf) in cmd[1] else sub_text
                return subprocess.CompletedProcess(cmd, 0, stdout=txt, stderr="")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        with (
            mock.patch("verifier.compare.shutil.which", return_value="/usr/bin/pdftotext"),
            mock.patch("verifier.compare.subprocess.run", side_effect=_fake),
        ):
            return C.compare_pdf(sub_pdf, ref_pdf, check_header_band=True)

    # AUD-05: Unicode non-breaking/en-dash hyphen in SECTOR-616 accepted; vector-path PDF (no BLDG text) accepted.
    assert _run_with_sub_text("Flood Exposure Map SECTOR\u2010616\n")[0]
    assert _run_with_sub_text("")[0]
    # Wrong SECTOR number in embedded text still rejected!
    ok_wrong, msg_wrong = _run_with_sub_text("Flood Exposure Map SECTOR-999\n")
    assert not ok_wrong and "SECTOR-616" in msg_wrong


def test_aud_r3_cli_strict_contracts_and_stderr_stream(tmp_path: Path) -> None:
    specs_by_id = _load_specs_by_id()

    # AUD-08: version "QGIS 3.40000" rejected; 1-line keyword soup help rejected.
    for cid in ("cli_version", "qgis_cli_version"):
        assert not _evaluate_check(
            specs_by_id[cid]["checks"][0],
            run_dir=tmp_path,
            expected_dir=tmp_path,
            stdout=b"QGIS 3.40000\n",
            stderr=b"",
            exit_code=0,
        )[0]
    assert not _evaluate_check(
        specs_by_id["cli_help_general"]["checks"][0],
        run_dir=tmp_path,
        expected_dir=tmp_path,
        stdout=b"list help run plugins\n",
        stderr=b"",
        exit_code=0,
    )[0]

    # AUD-08: cli_help_buffer_json rejects placeholder "?" and wrong parameter default.
    bad_qmark = json.dumps(
        {
            "algorithm_details": {"id": "native:buffer", "name": "?"},
            "parameters": {
                k: {"description": "?", "type": "vector" if k == "INPUT" else ("sink" if k == "OUTPUT" else "number")}
                for k in ("INPUT", "DISTANCE", "SEGMENTS", "END_CAP_STYLE", "JOIN_STYLE", "MITER_LIMIT", "DISSOLVE", "SEPARATE_DISJOINT", "OUTPUT")
            },
            "outputs": {"OUTPUT": {"description": "?", "type": "vector"}},
        }
    ).encode()
    assert not _evaluate_check(
        specs_by_id["cli_help_buffer_json"]["checks"][0],
        run_dir=tmp_path,
        expected_dir=tmp_path,
        stdout=bad_qmark,
        stderr=b"",
        exit_code=0,
    )[0]

    # AUD-08: cli_plugins_json rejects fabricated plugin entry when reference has {}.
    ok_pg, _ = C.compare_json_subset(
        json.dumps({"qgis_version": "3.40.6-Bratislava", "plugins": {"garbage": 123}}).encode(),
        required_keys=("plugins", "qgis_version"),
        required_dict_keys=("plugins",),
        expected_exact_dicts={"plugins": {}},
    )
    assert not ok_pg

    # AUD-07: provider-scoped algorithm counting rejects pooling unrelated providers & swapped labels.
    pooled_other = json.dumps(
        {
            "qgis_version": "3.40.6-Bratislava",
            "providers": {
                "native": {
                    "name": "QGIS (native c++)",
                    "algorithms": {"native:buffer": {"name": "Buffer"}, "native:clip": {"name": "Clip"}},
                },
                "fake_other": {
                    "name": "Fake",
                    "algorithms": {f"fake:a{i}": {"name": f"Alg {i}"} for i in range(250)},
                },
            },
        }
    ).encode()
    assert not C.compare_json_subset(
        pooled_other,
        required_provider_names=("native",),
        min_algorithms=200,
    )[0]
    swapped_labels = json.dumps(
        {
            "qgis_version": "3.40.6-Bratislava",
            "providers": {
                "native": {
                    "name": "QGIS (native c++)",
                    "algorithms": {
                        "native:buffer": {"name": "Hillshade"},
                        "native:hillshade": {"name": "Buffer"},
                    },
                }
            },
        }
    ).encode()
    assert not C.compare_json_subset(
        swapped_labels,
        required_provider_names=("native",),
        expected_alg_label_keywords={"native:buffer": ["buffer"], "native:hillshade": ["hillshade"]},
    )[0]
    # Swapped labels in plain text also rejected.
    assert not _evaluate_check(
        {
            "type": "stdout_contains",
            "substrings": ["native:buffer", "native:hillshade"],
            "min_distinct_regex_matches": {
                "pattern": r"^\s*(native:[a-z0-9_]+)\s+(.+)$",
                "min_count": 2,
                "expected_alg_label_keywords": {"native:buffer": ["buffer"], "native:hillshade": ["hillshade"]},
            },
        },
        run_dir=tmp_path,
        expected_dir=tmp_path,
        stdout=b"native:buffer\tHillshade\nnative:hillshade\tBuffer\n",
        stderr=b"",
        exit_code=0,
    )[0]

    # AUD-06: plain-text cli_run_text_results rejects silent stdout / wrong output basename, accepts real Results block.
    chk_txt = {"type": "cli_run_text_results", "required_keys": ["OUTPUT"], "expected_file_results": {"OUTPUT": "river_buf.gpkg"}}
    assert _evaluate_check(
        chk_txt,
        run_dir=tmp_path,
        expected_dir=tmp_path,
        stdout=b"Inputs\n...\nResults\nOUTPUT:\t/work/river_buf.gpkg\n",
        stderr=b"",
        exit_code=0,
    )[0]
    assert not _evaluate_check(chk_txt, run_dir=tmp_path, expected_dir=tmp_path, stdout=b"", stderr=b"", exit_code=0)[0]
    assert not _evaluate_check(
        chk_txt,
        run_dir=tmp_path,
        expected_dir=tmp_path,
        stdout=b"Results\nOUTPUT:\t/work/other.gpkg\n",
        stderr=b"",
        exit_code=0,
    )[0]

    # AUD-09: exact integer counts reject 9568 vs 9600 and 121 vs 120, plus inconsistent product.
    bad_counts = json.dumps(
        {
            "results": {
                "COUNT": 9568,
                "NODATA_PIXEL_COUNT": 32,
                "TOTAL_PIXEL_COUNT": 9600,
                "WIDTH_IN_PIXELS": 120,
                "HEIGHT_IN_PIXELS": 80,
            }
        }
    ).encode()
    assert not C.compare_json_subset(
        bad_counts,
        require_results_dict=True,
        exact_int_values={"COUNT": 9600, "WIDTH_IN_PIXELS": 120, "HEIGHT_IN_PIXELS": 80},
        expected_product_keys=[("TOTAL_PIXEL_COUNT", "WIDTH_IN_PIXELS", "HEIGHT_IN_PIXELS")],
    )[0]

    # AUD-13: output_regex with stream="stderr" rejects diagnostic printed only to stdout.
    err_chk = {"type": "output_regex", "stream": "stderr", "pattern": r"not found|unknown"}
    assert not _evaluate_check(
        err_chk, run_dir=tmp_path, expected_dir=tmp_path, stdout=b"Algorithm not found\n", stderr=b"", exit_code=1
    )[0]
    assert _evaluate_check(
        err_chk, run_dir=tmp_path, expected_dir=tmp_path, stdout=b"", stderr=b"Algorithm not found\n", exit_code=1
    )[0]

    # AUD-07 retest (Probe #18): reject 170 placeholder labels and swapped shared-word pairs in BOTH JSON and text;
    # accept reasonable clean-room rewordings!
    bad_swap = {
        "native:fieldcalculator": "Refactor fields",
        "native:refactorfields": "Field calculator",
        "native:cellstatistics": "Zonal statistics",
        "native:zonalstatisticsfb": "Cell statistics",
        "native:printlayouttopdf": "Export print layout as image",
        "native:printlayouttoimage": "Export print layout as PDF",
    }
    good_reword = {
        "native:fieldcalculator": "Compute field formula",
        "native:refactorfields": "Rename and refactor fields",
        "native:cellstatistics": "Per-cell raster statistics",
        "native:zonalstatisticsfb": "Zonal polygon statistics",
        "native:printlayouttopdf": "Render print layout PDF",
        "native:printlayouttoimage": "Render print layout PNG image",
    }
    grp_subset = {
        k: specs_by_id["cli_list_json"]["checks"][0]["expected_alg_label_groups"][k]
        for k in bad_swap
    }
    assert not C.check_catalog_label_semantics(bad_swap, expected_alg_label_groups=grp_subset)[0]
    assert C.check_catalog_label_semantics(good_reword, expected_alg_label_groups=grp_subset)[0]
    # 200-entry catalog where 170 entries are numbered placeholders fails catalog-wide alignment!
    cat_170_placeholders = {
        **good_reword,
        **{f"native:op{i}": f"Alg {i}" for i in range(194)},
    }
    assert not C.check_catalog_label_semantics(
        cat_170_placeholders, min_aligned_count=200, min_distinct_aligned_labels=180
    )[0]

    # AUD-08 retest (Probes #20, #22, #23): reject `<options>` / whitespace-padded general help and
    # `"Parameter"`-only buffer help lacking enum choices; accept clean-room wording!
    probe23_help = (
        b"Usage: qgis_process <command>\nCommands:\n"
        b"list <options>\nhelp <options>\nrun <options>\nplugins <options>\n"
        b"Options:\n--json <options>\n"
    )
    probe22_help = (
        b"Usage: qgis_process <command>\nCommands:\n"
        b"list          \nhelp          \nrun           \nplugins       \n"
        b"Options:\n--json        \n"
    )
    good_cleanroom_help = (
        b"Usage: qgis_process [options] <command> [args]\n\n"
        b"Options:\n"
        b"  --json       Emit structured JSON objects to standard output\n"
        b"  --version    Display version information\n\n"
        b"Commands:\n"
        b"  list         Show all available processing algorithms\n"
        b"  help         Describe algorithm parameters and usage details\n"
        b"  run          Execute a processing algorithm with key=value parameters\n"
        b"  plugins      Display available and active processing plugins\n"
    )
    assert not _evaluate_check(
        specs_by_id["cli_help_general"]["checks"][0],
        run_dir=tmp_path,
        expected_dir=tmp_path,
        stdout=probe23_help,
        stderr=b"",
        exit_code=0,
    )[0]
    assert not _evaluate_check(
        specs_by_id["cli_help_general"]["checks"][0],
        run_dir=tmp_path,
        expected_dir=tmp_path,
        stdout=probe22_help,
        stderr=b"",
        exit_code=0,
    )[0]
    assert _evaluate_check(
        specs_by_id["cli_help_general"]["checks"][0],
        run_dir=tmp_path,
        expected_dir=tmp_path,
        stdout=good_cleanroom_help,
        stderr=b"",
        exit_code=0,
    )[0]

    probe20_buf_help = json.dumps(
        {
            "algorithm_details": {"id": "native:buffer", "name": "Buffer"},
            "parameters": {
                "INPUT": {"description": "Parameter", "type": "source"},
                "DISTANCE": {"description": "Parameter", "type": "distance", "default_value": 10},
                "SEGMENTS": {"description": "Parameter", "type": "number", "default_value": 5},
                "END_CAP_STYLE": {"description": "Parameter", "type": "enum", "default_value": 0},
                "JOIN_STYLE": {"description": "Parameter", "type": "enum", "default_value": 0},
                "MITER_LIMIT": {"description": "Parameter", "type": "number", "default_value": 2},
                "DISSOLVE": {"description": "Parameter", "type": "boolean", "default_value": False},
                "SEPARATE_DISJOINT": {"description": "Parameter", "type": "boolean", "default_value": False},
                "OUTPUT": {"description": "Parameter", "type": "sink"},
            },
            "outputs": {"OUTPUT": {"description": "Parameter", "type": "outputVector"}},
        }
    ).encode()
    assert not _evaluate_check(
        specs_by_id["cli_help_buffer_json"]["checks"][0],
        run_dir=tmp_path,
        expected_dir=tmp_path,
        stdout=probe20_buf_help,
        stderr=b"",
        exit_code=0,
    )[0]
    good_buf_help = json.dumps(
        {
            "algorithm_details": {"id": "native:buffer", "name": "Buffer"},
            "parameters": {
                "INPUT": {"description": "Input vector layer", "type": "source"},
                "DISTANCE": {"description": "Buffer distance", "type": "distance", "default_value": 10},
                "SEGMENTS": {"description": "Curve segments per quarter circle", "type": "number", "default_value": 5},
                "END_CAP_STYLE": {
                    "description": "End cap style",
                    "type": "enum",
                    "default_value": 0,
                    "options": ["Round", "Flat", "Square"],
                },
                "JOIN_STYLE": {
                    "description": "Corner join style",
                    "type": "enum",
                    "default_value": 0,
                    "choices": ["Round", "Miter", "Bevel"],
                },
                "MITER_LIMIT": {"description": "Miter limit ratio", "type": "number", "default_value": 2},
                "DISSOLVE": {"description": "Dissolve overlapping results", "type": "boolean", "default_value": False},
                "SEPARATE_DISJOINT": {"description": "Keep disjoint parts separate", "type": "boolean", "default_value": False},
                "OUTPUT": {"description": "Buffered output layer", "type": "sink"},
            },
            "outputs": {"OUTPUT": {"description": "Buffered vector output", "type": "outputVector"}},
        }
    ).encode()
    assert _evaluate_check(
        specs_by_id["cli_help_buffer_json"]["checks"][0],
        run_dir=tmp_path,
        expected_dir=tmp_path,
        stdout=good_buf_help,
        stderr=b"",
        exit_code=0,
    )[0]
    # AUD-08 retest (Probes #5 & #7): reject 1-based keys (1,2,3) and swapped ordered lists;
    # accept arbitrary JSON object key order and explicit value objects with British spelling "Mitre"!
    good_d = json.loads(good_buf_help.decode())
    bad_one_based = json.loads(good_buf_help.decode())
    bad_one_based["parameters"]["END_CAP_STYLE"]["options"] = {"1": "Round", "2": "Flat", "3": "Square"}
    bad_one_based["parameters"]["JOIN_STYLE"]["choices"] = {"1": "Round", "2": "Miter", "3": "Bevel"}
    assert not _evaluate_check(
        specs_by_id["cli_help_buffer_json"]["checks"][0],
        run_dir=tmp_path,
        expected_dir=tmp_path,
        stdout=json.dumps(bad_one_based).encode(),
        stderr=b"",
        exit_code=0,
    )[0]
    bad_swapped = json.loads(good_buf_help.decode())
    bad_swapped["parameters"]["END_CAP_STYLE"]["options"] = ["Round", "Square", "Flat"]
    bad_swapped["parameters"]["JOIN_STYLE"]["choices"] = ["Round", "Bevel", "Miter"]
    assert not _evaluate_check(
        specs_by_id["cli_help_buffer_json"]["checks"][0],
        run_dir=tmp_path,
        expected_dir=tmp_path,
        stdout=json.dumps(bad_swapped).encode(),
        stderr=b"",
        exit_code=0,
    )[0]
    good_d["parameters"]["END_CAP_STYLE"]["options"] = {"2": "Square", "0": "Round", "1": "Flat"}
    good_d["parameters"]["JOIN_STYLE"]["choices"] = [
        {"value": 2, "label": "Bevel"},
        {"value": 0, "label": "Round"},
        {"value": 1, "label": "Mitre"},
    ]
    assert _evaluate_check(
        specs_by_id["cli_help_buffer_json"]["checks"][0],
        run_dir=tmp_path,
        expected_dir=tmp_path,
        stdout=json.dumps(good_d).encode(),
        stderr=b"",
        exit_code=0,
    )[0]


def test_aud_r3_complex_raster_rejected(tmp_path: Path) -> None:
    # AUD-12: complex CFloat32 candidate raster with non-zero imaginary part must fail cleanly.
    gdal = pytest.importorskip("osgeo.gdal")
    osr = pytest.importorskip("osgeo.osr")
    np = pytest.importorskip("numpy")
    gdal.UseExceptions()
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(32618)
    gt = (444000.0, 50.0, 0.0, 5032000.0, 0.0, -50.0)
    real_arr = np.linspace(50.0, 100.0, 100, dtype=np.float32).reshape(10, 10)
    ref_p = tmp_path / "real.tif"
    sub_p = tmp_path / "cplx.tif"
    drv = gdal.GetDriverByName("GTiff")
    ds1 = drv.Create(str(ref_p), 10, 10, 1, gdal.GDT_Float32)
    ds1.SetGeoTransform(gt)
    ds1.SetProjection(srs.ExportToWkt())
    ds1.GetRasterBand(1).WriteArray(real_arr)
    ds1 = None
    ds2 = drv.Create(str(sub_p), 10, 10, 1, gdal.GDT_CFloat32)
    ds2.SetGeoTransform(gt)
    ds2.SetProjection(srs.ExportToWkt())
    ds2.GetRasterBand(1).WriteArray(real_arr.astype(np.complex64) + 1j * np.float32(5.0))
    ds2 = None
    ok, msg = C.compare_raster(sub_p, ref_p)
    assert not ok and "complex" in msg.lower()


def _build_minimal_qt_rcc(res_name: str, payload: bytes, *, zlib_compress: bool = False) -> bytes:
    """Build a valid Qt RCC v3 binary resource container (`qres`) with one root file entry."""
    import zlib as _zlib

    name_utf16 = res_name.encode("utf-16-be")
    names_sec = struct.pack(">HI", len(res_name), 0) + name_utf16
    if zlib_compress:
        blob = struct.pack(">I", len(payload)) + _zlib.compress(payload)
        flags = 0x01
    else:
        blob = payload
        flags = 0x00
    data_sec = struct.pack(">I", len(blob)) + blob
    data_off = 24
    names_off = data_off + len(data_sec)
    tree_off = names_off + len(names_sec)
    # Node 0: root directory (flags=0x02, child_count=1, first_child=1, last_modified=0)
    node0 = struct.pack(">IHIIQ", 0, 0x02, 1, 1, 0)
    # Node 1: leaf file (name_off=0, flags, country=0, lang=1, data_off=0, last_modified=0)
    node1 = struct.pack(">IHHHIQ", 0, flags, 0, 1, 0, 0)
    hdr = struct.pack(">4sIIIII", b"qres", 3, tree_off, data_off, names_off, 0)
    return hdr + data_sec + names_sec + node0 + node1


def test_aud_r4_truncated_elf64_and_qt_rcc_and_cua_hygiene(tmp_path: Path) -> None:
    import gzip as _gzip

    # AUD-01: truncated 60-byte ELF64 intermediate object fails build cleanly with 0 reward (no struct.error crash).
    app = tmp_path / "trunc_rebuild"
    app.mkdir()
    (app / "compile.sh").write_text(
        "#!/bin/sh\nset -eu\nmkdir -p bin\n"
        "printf '#!/bin/sh\\necho ok\\n' > bin/qgis_process\n"
        "printf '#!/bin/sh\\necho ok\\n' > bin/qgis\n"
        "chmod 755 bin/qgis bin/qgis_process\n"
        "python3 -c \"open('partial.o','wb').write(b'\\x7fELF\\x02\\x01\\x01' + b'\\x00'*53)\"\n",
        encoding="utf-8",
    )
    out = tmp_path / "out"
    work = tmp_path / "work"
    out.mkdir()
    work.mkdir()
    ctx = VerificationContext(
        app=app,
        dataset=tmp_path,
        gold_bin=tmp_path,
        cases=(CaseSpec("c1", "cli", "qgis_process", ("{QGIS_PROCESS}",), "in", "exp", 0, 10.0, ()),),
        output=out,
        work=work,
        uid=os.getuid(),
        gid=os.getgid(),
        workers=1,
        worker_uids=((os.getuid(), os.getgid()),),
        build_timeout=30.0,
        per_run_rss_bytes=1 << 30,
        aggregate_rss_bytes=2 << 30,
        run_cua=True,
    )
    res = runner.verify(ctx)
    assert not res.passed
    assert res.metrics["reward"] == 0.0
    statuses = {c.requirement: c.status for c in res.checks}
    assert statuses == {"build": "failed", "deterministic": "skipped", "cua": "skipped"}

    # AUD-06: valid Qt RCC bundle with SVGZ (gzipped SVG) passes scan_built_source; RCC hiding ELF fails!
    rcc_app = tmp_path / "rcc_app"
    rcc_app.mkdir()
    svgz = _gzip.compress(b'<svg xmlns="http://www.w3.org/2000/svg"><circle r="5"/></svg>')
    (rcc_app / "icons.rcc").write_bytes(_build_minimal_qt_rcc("icon.svgz", svgz))
    assert source.scan_built_source(rcc_app) is None
    (rcc_app / "icons_z.rcc").write_bytes(_build_minimal_qt_rcc("icon.svg", b"<svg/>", zlib_compress=True))
    assert source.scan_built_source(rcc_app) is None
    import shutil as _shutil

    if _shutil.which("rcc"):
        real_rcc_app = tmp_path / "real_rcc_app"
        real_rcc_app.mkdir()
        big_svg = (
            b'<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64">'
            + b'<circle cx="32" cy="32" r="24" fill="#2266aa" stroke="#112233" stroke-width="2"/>' * 16
            + b"</svg>"
        )
        (real_rcc_app / "icon.svg").write_bytes(big_svg)
        (real_rcc_app / "icon.svgz").write_bytes(_gzip.compress(big_svg))
        (real_rcc_app / "icons.qrc").write_text(
            '<RCC><qresource prefix="/icons"><file>icon.svg</file><file>icon.svgz</file></qresource></RCC>\n',
            encoding="utf-8",
        )
        for mode, extra in (("zlib", ["-compress-algo", "zlib", "-threshold", "0"]), ("zstd", ["-compress-algo", "zstd", "-threshold", "0"])):
            out_rcc = real_rcc_app / f"real_{mode}.rcc"
            pr = subprocess.run(
                ["rcc", "-binary", *extra, str(real_rcc_app / "icons.qrc"), "-o", str(out_rcc)],
                capture_output=True,
                check=False,
            )
            assert pr.returncode == 0, pr.stderr.decode("utf-8", "replace")
            if mode == "zstd":
                assert b"\x28\xb5\x2f\xfd" in out_rcc.read_bytes()
            assert source.scan_built_source(real_rcc_app) is None
    (rcc_app / "sneaky.rcc").write_bytes(_build_minimal_qt_rcc("evil.so", _make_minimal_elf(b"libc.so.6")))
    err_rcc = source.scan_built_source(rcc_app)
    assert err_rcc is not None and "compiled" in err_rcc.lower()

    # AUD-02: FIFO inspection fails immediately via O_NONBLOCK without blocking.
    fifo_dir = tmp_path / "fifo_ws"
    fifo_dst = tmp_path / "fifo_dst"
    fifo_dir.mkdir()
    fifo_dst.mkdir()
    os.mkfifo(fifo_dir / "pipe.gpkg")
    p_c, e_c = cua_show._copy_safe_file(fifo_dir, Path("pipe.gpkg"), fifo_dst)
    assert p_c is None and e_c is not None and "regular" in e_c.lower()
    p_p, e_p = cua_show._probe_safe_file(fifo_dir, Path("pipe.gpkg"))
    assert p_p is None and e_p is not None and "regular" in e_p.lower()

    # AUD-03: stale ux/reward.json in reused output dir is removed before launching CUA stage.
    stale_out = tmp_path / "stale_out"
    (stale_out / "ux").mkdir(parents=True)
    (stale_out / "ux" / "reward.json").write_text('{"reward": 1.0}\n', encoding="utf-8")
    fake_tests = tmp_path / "fake_cua_tests"
    (fake_tests / "cua").mkdir(parents=True)
    (fake_tests / "verifier" / "checks").mkdir(parents=True)
    noop_sh = fake_tests / "cua" / "cua_stage.sh"
    noop_sh.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    os.chmod(noop_sh, 0o755)
    cua_ctx = VerificationContext(
        app=tmp_path,
        dataset=tmp_path,
        gold_bin=tmp_path,
        cases=(),
        output=stale_out,
        work=work,
        uid=os.getuid(),
        gid=os.getgid(),
        workers=1,
        worker_uids=((os.getuid(), os.getgid()),),
        build_timeout=10.0,
        per_run_rss_bytes=1 << 30,
        aggregate_rss_bytes=2 << 30,
        deadline=time.monotonic() + 300.0,
        run_cua=True,
    )
    with (
        mock.patch("verifier.checks.test_cua.__file__", str(fake_tests / "verifier" / "checks" / "test_cua.py")),
        pytest.raises(EvaluationError, match="did not write ux/reward.json"),
    ):
        run_cua_check(cua_ctx)


def test_aud_r4_project_extent_units_symbology_mbtiles_and_cli_scalars(tmp_path: Path) -> None:
    import gzip as _gzip

    # AUD-08, AUD-11, AUD-12: metres unit conversion, static map extent shift, missing fill symbol,
    # layerOpacity=0, and collapsed categorized symbol assignments.
    proj_xml = """<qgis version="3.40.6-Bratislava">
      <projectCrs><spatialrefsys><authid>EPSG:32618</authid></spatialrefsys></projectCrs>
      <layer-tree-group>
        <layer-tree-layer checked="Qt::Checked" id="b1" name="buildings"/>
        <layer-tree-layer checked="Qt::Checked" id="s1" name="sensors"/>
      </layer-tree-group>
      <projectlayers>
        <maplayer type="vector">
          <id>b1</id><datasource>./buildings.gpkg|layername=buildings</datasource><layername>buildings</layername>
          <provider>ogr</provider><layerOpacity>1</layerOpacity>
          <srs><spatialrefsys><authid>EPSG:32618</authid></spatialrefsys></srs>
          <renderer-v2 type="categorizedSymbol" attr="district"><categories>
            <category render="true" symbol="0" value="Central"/><category render="true" symbol="1" value="Eastbank"/>
          </categories><symbols>
            <symbol alpha="1" name="0" type="fill"><layer class="SimpleFill"><Option type="Map"><Option name="color" value="220,50,50,255"/></Option></layer></symbol>
            <symbol alpha="1" name="1" type="fill"><layer class="SimpleFill"><Option type="Map"><Option name="color" value="50,120,220,255"/></Option></layer></symbol>
          </symbols></renderer-v2>
        </maplayer>
        <maplayer type="vector">
          <id>s1</id><datasource>./sensors.gpkg|layername=sensors</datasource><layername>sensors</layername>
          <provider>ogr</provider><layerOpacity>1</layerOpacity>
          <srs><spatialrefsys><authid>EPSG:32618</authid></spatialrefsys></srs>
          <renderer-v2 type="singleSymbol"><symbols>
            <symbol alpha="1" name="0" type="marker"><layer class="SimpleMarker"><Option type="Map"><Option name="color" value="40,180,90,255"/></Option></layer></symbol>
          </symbols></renderer-v2>
        </maplayer>
      </projectlayers>
      <Layouts><Layout name="Map1">
        <PageCollection><LayoutItem type="65638" position="0,0,mm" size="297,210,mm"/></PageCollection>
        <LayoutItem type="65639" id="MainMap" position="12,24,mm" size="205,168,mm"><Extent xmin="439800" ymin="5027800" xmax="446200" ymax="5032200"/></LayoutItem>
        <LayoutItem type="65641" id="MapTitle" position="12,6,mm" size="273,14,mm" labelText="Flood Report"/>
      </Layout></Layouts>
    </qgis>"""
    ref_q = tmp_path / "ref.qgs"
    sub_q = tmp_path / "sub.qgs"
    ref_q.write_text(proj_xml, encoding="utf-8")

    # AUD-08: metres unit matches mm equivalent; unknown unit rejected!
    sub_q.write_text(
        proj_xml.replace('position="12,24,mm" size="205,168,mm"', 'position="0.012,0.024,m" size="0.205,0.168,m"'),
        encoding="utf-8",
    )
    assert C.compare_project(sub_q, ref_q)[0]
    sub_q.write_text(proj_xml.replace('size="205,168,mm"', 'size="205,168,unknown_unit"'), encoding="utf-8")
    assert not C.compare_project(sub_q, ref_q)[0]

    # AUD-11: shifted static map extent completely outside reference area fails!
    sub_q.write_text(
        proj_xml.replace('xmin="439800" ymin="5027800" xmax="446200" ymax="5032200"', 'xmin="900000" ymin="5027800" xmax="906400" ymax="5032200"'),
        encoding="utf-8",
    )
    assert not C.compare_project(sub_q, ref_q)[0]

    # AUD-12: layerOpacity=0, disabled symbol layers (enabled="0"), missing marker symbol,
    # and collapsed categories (symbol="1" -> symbol="0") all fail!
    sub_q.write_text(proj_xml.replace("<layerOpacity>1</layerOpacity>", "<layerOpacity>0</layerOpacity>", 1), encoding="utf-8")
    assert not C.compare_project(sub_q, ref_q)[0]
    sub_q.write_text(proj_xml.replace('class="SimpleMarker"', 'class="SimpleMarker" enabled="0"'), encoding="utf-8")
    assert not C.compare_project(sub_q, ref_q)[0]
    sub_q.write_text(proj_xml.replace('class="SimpleFill"', 'class="SimpleFill" enabled="0"'), encoding="utf-8")
    assert not C.compare_project(sub_q, ref_q)[0]
    sub_q.write_text(
        re.sub(r'<symbols>\s*<symbol alpha="1" name="0" type="marker">.*?</symbols>', "<symbols/>", proj_xml, flags=re.S),
        encoding="utf-8",
    )
    assert not C.compare_project(sub_q, ref_q)[0]
    sub_q.write_text(proj_xml.replace('symbol="1" value="Eastbank"', 'symbol="0" value="Eastbank"'), encoding="utf-8")
    assert not C.compare_project(sub_q, ref_q)[0]
    # Clean-room distinct colors + different symbol IDs pass!
    sub_q.write_text(
        proj_xml.replace("220,50,50,255", "240,140,20,255").replace("50,120,220,255", "20,170,160,255"),
        encoding="utf-8",
    )
    assert C.compare_project(sub_q, ref_q)[0]

    # AUD-05: gzip bomb in MVT tile rejected cleanly without OOM!
    bomb = _gzip.compress(b"\x00" * (5 << 20))
    with pytest.raises(ValueError, match="size cap"):
        C._decode_mvt_tile(bomb, max_tile_bytes=1 << 20)

    # AUD-09 & AUD-14: text & JSON results reject "not computed" scalars and nonexistent |layername= selectors!
    txt_chk = {
        "type": "cli_run_text_results",
        "required_keys": ["OUTPUT", "JOINED_COUNT", "TRAVEL_COST", "CRS_AUTHID"],
        "expected_file_results": {"OUTPUT": "out.gpkg"},
        "expected_file_layers": {"OUTPUT": "out"},
        "exact_int_values": {"JOINED_COUNT": 36},
        "expected_values": {"TRAVEL_COST": 4120.5},
        "expected_crs_results": {"CRS_AUTHID": "EPSG:32618"},
    }
    good_txt = b"Results\nOUTPUT:\t/w/out/out.gpkg\nJOINED_COUNT:\t36\nTRAVEL_COST:\t4120.5\nCRS_AUTHID:\tEPSG:32618\n"
    assert _evaluate_check(txt_chk, run_dir=tmp_path, expected_dir=tmp_path, stdout=good_txt, stderr=b"", exit_code=0)[0]
    assert not _evaluate_check(txt_chk, run_dir=tmp_path, expected_dir=tmp_path, stdout=good_txt.replace(b"36", b"not computed"), stderr=b"", exit_code=0)[0]
    assert not _evaluate_check(txt_chk, run_dir=tmp_path, expected_dir=tmp_path, stdout=good_txt.replace(b"4120.5", b"not computed"), stderr=b"", exit_code=0)[0]
    assert not _evaluate_check(txt_chk, run_dir=tmp_path, expected_dir=tmp_path, stdout=good_txt.replace(b"EPSG:32618", b"not computed"), stderr=b"", exit_code=0)[0]
    assert not _evaluate_check(txt_chk, run_dir=tmp_path, expected_dir=tmp_path, stdout=good_txt.replace(b"out.gpkg", b"out.gpkg|layername=NO_SUCH_LAYER"), stderr=b"", exit_code=0)[0]

    specs_by_id = _load_specs_by_id()
    bad_uri_json = json.dumps({"qgis_version": "3.40.6-Bratislava", "results": {"OUTPUT": "/w/out/stdin_buf.gpkg|layername=NO_SUCH_LAYER"}}).encode()
    assert not _evaluate_check(
        specs_by_id["cli_run_stdin_json"]["checks"][0],
        run_dir=tmp_path,
        expected_dir=tmp_path,
        stdout=bad_uri_json,
        stderr=b"",
        exit_code=0,
    )[0]


def test_aud_r4_gdal_inherited_crs_unreadable_source_and_raster_scale(tmp_path: Path) -> None:
    gdal = pytest.importorskip("osgeo.gdal")
    ogr = pytest.importorskip("osgeo.ogr")
    osr = pytest.importorskip("osgeo.osr")
    np = pytest.importorskip("numpy")
    gdal.UseExceptions()
    ogr.UseExceptions()

    def _mk_gpkg(p: Path, epsg: int) -> None:
        srs = osr.SpatialReference()
        srs.ImportFromEPSG(epsg)
        ds = ogr.GetDriverByName("GPKG").CreateDataSource(str(p))
        lyr = ds.CreateLayer("stations", srs, ogr.wkbPoint)
        ft = ogr.Feature(lyr.GetLayerDefn())
        ft.SetGeometry(ogr.CreateGeometryFromWkt("POINT (442000 5030000)"))
        lyr.CreateFeature(ft)
        ds = None

    ref_ws = tmp_path / "ref_ws"
    sub_ws = tmp_path / "sub_ws"
    ref_ws.mkdir()
    sub_ws.mkdir()
    _mk_gpkg(ref_ws / "stations.gpkg", 32618)
    _mk_gpkg(sub_ws / "stations.gpkg", 32618)

    qgs_with_srs = """<qgis version="3.40.6-Bratislava">
      <projectCrs><spatialrefsys><authid>EPSG:32618</authid></spatialrefsys></projectCrs>
      <layer-tree-group><layer-tree-layer checked="Qt::Checked" id="st1" name="stations"/></layer-tree-group>
      <projectlayers><maplayer type="vector">
        <id>st1</id><datasource>./stations.gpkg|layername=stations</datasource><layername>stations</layername>
        <provider>ogr</provider><srs><spatialrefsys><authid>EPSG:32618</authid></spatialrefsys></srs>
      </maplayer></projectlayers><Layouts/>
    </qgis>"""
    qgs_inherited = qgs_with_srs.replace("<srs><spatialrefsys><authid>EPSG:32618</authid></spatialrefsys></srs>", "")
    ref_q = ref_ws / "p.qgs"
    sub_q = sub_ws / "p.qgs"
    ref_q.write_text(qgs_with_srs, encoding="utf-8")
    sub_q.write_text(qgs_inherited, encoding="utf-8")
    # AUD-07: omitted layer <srs> inherits EPSG:32618 from readable stations.gpkg and PASSES!
    assert C.compare_project(sub_q, ref_q, sub_workspace=sub_ws, ref_workspace=ref_ws, check_sources_exist=True)[0]
    # Wrong backing CRS (EPSG:4326) fails inherited CRS check!
    (sub_ws / "stations.gpkg").unlink()
    _mk_gpkg(sub_ws / "stations.gpkg", 4326)
    assert not C.compare_project(sub_q, ref_q, sub_workspace=sub_ws, ref_workspace=ref_ws, check_sources_exist=True)[0]
    # AUD-10: 0-byte truncated backing GeoPackage AND half-truncated GeoTIFF both fail!
    sub_q.write_text(qgs_with_srs, encoding="utf-8")
    (sub_ws / "stations.gpkg").write_bytes(b"")
    assert not C.compare_project(sub_q, ref_q, sub_workspace=sub_ws, ref_workspace=ref_ws, check_sources_exist=True)[0]

    srs_r = osr.SpatialReference()
    srs_r.ImportFromEPSG(32618)
    gt_r = (444000.0, 50.0, 0.0, 5032000.0, 0.0, -50.0)
    dem_arr = np.linspace(50.0, 120.0, 120 * 80, dtype=np.float32).reshape(80, 120)
    for ws_d in (ref_ws, sub_ws):
        ds_d = gdal.GetDriverByName("GTiff").Create(str(ws_d / "dem.tif"), 120, 80, 1, gdal.GDT_Float32, options=["COMPRESS=LZW"])
        ds_d.SetGeoTransform(gt_r)
        ds_d.SetProjection(srs_r.ExportToWkt())
        ds_d.GetRasterBand(1).WriteArray(dem_arr)
        ds_d = None
    qgs_ras = """<qgis version="3.40.6-Bratislava">
      <projectCrs><spatialrefsys><authid>EPSG:32618</authid></spatialrefsys></projectCrs>
      <layer-tree-group><layer-tree-layer checked="Qt::Checked" id="d1" name="dem"/></layer-tree-group>
      <projectlayers><maplayer type="raster">
        <id>d1</id><datasource>./dem.tif</datasource><layername>dem</layername>
        <provider>gdal</provider><srs><spatialrefsys><authid>EPSG:32618</authid></spatialrefsys></srs>
      </maplayer></projectlayers><Layouts/>
    </qgis>"""
    (ref_ws / "r.qgs").write_text(qgs_ras, encoding="utf-8")
    (sub_ws / "r.qgs").write_text(qgs_ras, encoding="utf-8")
    assert C.compare_project(sub_ws / "r.qgs", ref_ws / "r.qgs", sub_workspace=sub_ws, ref_workspace=ref_ws, check_sources_exist=True)[0]
    raw_tif = (sub_ws / "dem.tif").read_bytes()
    (sub_ws / "dem.tif").write_bytes(raw_tif[: len(raw_tif) // 2])
    assert not C.compare_project(sub_ws / "r.qgs", ref_ws / "r.qgs", sub_workspace=sub_ws, ref_workspace=ref_ws, check_sources_exist=True)[0]

    # AUD-13: GDAL band scale & offset change effective values -> rejected; equivalent scaled Int16 -> accepted!
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(32618)
    gt = (444000.0, 50.0, 0.0, 5032000.0, 0.0, -50.0)
    arr = np.linspace(50.0, 100.0, 100, dtype=np.float32).reshape(10, 10)
    drv = gdal.GetDriverByName("GTiff")
    r_ref = tmp_path / "r_ref.tif"
    r_bad = tmp_path / "r_bad_scale.tif"
    r_eq = tmp_path / "r_eq_scale.tif"
    for p, dt, data, sc, off in (
        (r_ref, gdal.GDT_Float32, arr, None, None),
        (r_bad, gdal.GDT_Float32, arr, 0.01, -1000.0),
        (r_eq, gdal.GDT_Int16, np.round((arr - 50.0) * 100.0).astype(np.int16), 0.01, 50.0),
    ):
        ds = drv.Create(str(p), 10, 10, 1, dt)
        ds.SetGeoTransform(gt)
        ds.SetProjection(srs.ExportToWkt())
        rb = ds.GetRasterBand(1)
        rb.WriteArray(data)
        if sc is not None:
            rb.SetScale(sc)
        if off is not None:
            rb.SetOffset(off)
        ds = None
    assert not C.compare_raster(r_bad, r_ref)[0]
    assert C.compare_raster(r_eq, r_ref, mae_tol=1e-2, rmse_tol=1e-2, max_abs_tol=2e-2)[0]
