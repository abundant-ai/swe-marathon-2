"""Unit and regression tests for openscad-rebuild verifier, CUA helpers, and Dockerfiles."""
from __future__ import annotations

import importlib.util
import io
import json
import os
import re
import struct
import subprocess
import sys
import types
from pathlib import Path
from unittest import mock

import pytest
from PIL import Image

TASK_ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = TASK_ROOT / "tests"
VERIFIER_DIR = TESTS_DIR / "verifier"
CUA_DIR = TESTS_DIR / "cua"

sys.path.insert(0, str(VERIFIER_DIR))
import compare  # noqa: E402
import gui_grade  # noqa: E402
import perf  # noqa: E402
import replay  # noqa: E402
import source  # noqa: E402


def _load_show():
    spec = importlib.util.spec_from_file_location("cua_show", CUA_DIR / "show.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


show = _load_show()


def _make_png(size=(64, 64), bg=(255, 255, 229), fg_box=(16, 16, 48, 48), fg_color=(70, 130, 180), compress_level=6) -> bytes:
    img = Image.new("RGB", size, bg)
    if fg_box is not None:
        px = img.load()
        for x in range(fg_box[0], fg_box[2]):
            for y in range(fg_box[1], fg_box[3]):
                px[x, y] = fg_color
    buf = io.BytesIO()
    img.save(buf, format="PNG", compress_level=compress_level)
    return buf.getvalue()


def _make_bmp(size=(64, 64), bg=(255, 255, 229), fg_box=(16, 16, 48, 48), fg_color=(70, 130, 180)) -> bytes:
    img = Image.new("RGB", size, bg)
    px = img.load()
    for x in range(fg_box[0], fg_box[2]):
        for y in range(fg_box[1], fg_box[3]):
            px[x, y] = fg_color
    buf = io.BytesIO()
    img.save(buf, format="BMP")
    return buf.getvalue()


# ------------------------------------------------------------------ show.py confinement
def test_show_confinement_blocks_symlinks_and_traversal(tmp_path: Path) -> None:
    sub = tmp_path / "sub"
    ref = tmp_path / "ref"
    (sub / "nested").mkdir(parents=True)
    ref.mkdir()
    secret = ref / "secret.txt"
    secret.write_text("TOP SECRET")
    (sub / "ok.txt").write_text("hello")
    (sub / "nested" / "deep.txt").write_text("deep")
    # Leaf symlink outside root
    (sub / "leaf_link.txt").symlink_to(secret)
    # Intermediate directory symlink outside root (would defeat leaf-only O_NOFOLLOW!)
    (sub / "dir_link").symlink_to(ref)

    data, info, sha = show.read_submission(str(sub), "ok.txt")
    assert data == b"hello" and sha is not None and "5 bytes" in info

    data, _info, _sha = show.read_submission(str(sub), "nested/deep.txt")
    assert data == b"deep"

    # Leaf symlink rejected
    data, why, sha = show.read_submission(str(sub), "leaf_link.txt")
    assert data is None and sha is None and "link" in why

    # Intermediate symlink rejected via dir_fd + O_NOFOLLOW walk
    data, why, sha = show.read_submission(str(sub), "dir_link/secret.txt")
    assert data is None and sha is None and "link" in why

    # Parent traversal & absolute paths rejected
    for bad in ("../ref/secret.txt", "nested/../../ref/secret.txt", str(secret), "ok\x00.txt"):
        data, why, sha = show.read_submission(str(sub), bad)
        assert data is None and sha is None, f"expected rejection for {bad!r}, got {why!r}"

    # FIFO / non-regular file rejected
    fifo = sub / "pipe"
    os.mkfifo(fifo)
    data, why, sha = show.read_submission(str(sub), "pipe")
    assert data is None and sha is None and "regular" in why

    # Directory listing rejects intermediate symlink & traversal
    rows, err = show.list_submission(str(sub), "dir_link")
    assert rows is None and "link" in err
    rows, err = show.list_submission(str(sub), "../ref")
    assert rows is None and "inside" in err
    rows, err = show.list_submission(str(sub), ".")
    assert rows is not None and any(e == "leaf_link.txt" and k == "link" for e, k, _ in rows)


def test_show_submission_and_reference_reads_are_separate(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("abc")
    with mock.patch.object(show, "_run_as_submission", wraps=show._run_as_submission) as spy:
        data_sub, _, _ = show.read_side("SUBMISSION", str(tmp_path), "a.txt")
        assert data_sub == b"abc"
        assert spy.call_count == 1
        data_ref, _, _ = show.read_side("REFERENCE", str(tmp_path), "a.txt")
        assert data_ref == b"abc"
        assert spy.call_count == 1  # reference read never goes through submission path


# ------------------------------------------------------------------ show.py PNG & mesh & clip
def test_show_png_pixel_comparison() -> None:
    ref_png = _make_png(compress_level=9)
    sub_same_diff_bytes = _make_png(compress_level=1)
    assert ref_png != sub_same_diff_bytes  # different container bytes
    ok, detail, _, _ = show.compare_png_bytes(sub_same_diff_bytes, ref_png)
    assert ok, detail

    # Blank PNG of identical dimensions fails!
    blank_png = _make_png(fg_box=None)
    ok, detail, _, _ = show.compare_png_bytes(blank_png, ref_png)
    assert not ok and "blank" in detail

    # Wrong shape PNG fails!
    wrong_png = _make_png(fg_box=(2, 2, 18, 18), fg_color=(200, 30, 30))
    ok, detail, _, _ = show.compare_png_bytes(wrong_png, ref_png)
    assert not ok

    # Non-PNG (BMP) fails!
    bmp = _make_bmp()
    ok, detail, _, _ = show.compare_png_bytes(bmp, ref_png)
    assert not ok and "not a PNG" in detail

    # Truncated PNG fails!
    ok, detail, _, _ = show.compare_png_bytes(ref_png[:40], ref_png)
    assert not ok


def test_show_mesh_validation() -> None:
    # Valid 1-triangle binary STL
    tri = struct.pack("<12fH", 0, 0, 1, 0, 0, 0, 10, 0, 0, 0, 10, 0, 0)
    binstl = b"test".ljust(80, b" ") + struct.pack("<I", 1) + tri
    info = show.inspect_mesh("stl", binstl)
    assert info["ok"] and info["kind"] == "binary STL" and info["faces"] == 1

    # Truncated binary STL fails
    assert not show.inspect_mesh("stl", binstl[:-5])["ok"]

    # Valid OFF and invalid face index OFF
    off_ok = b"OFF\n3 1 0\n0 0 0\n10 0 0\n0 10 0\n3 0 1 2\n"
    off_bad = b"OFF\n3 1 0\n0 0 0\n10 0 0\n0 10 0\n3 0 1 9\n"
    assert show.inspect_mesh("off", off_ok)["ok"]
    assert not show.inspect_mesh("off", off_bad)["ok"]

    # Valid OBJ and out-of-range OBJ
    obj_ok = b"v 0 0 0\nv 10 0 0\nv 0 10 0\nf 1 2 3\n"
    obj_bad = b"v 0 0 0\nv 10 0 0\nv 0 10 0\nf 1 2 5\n"
    assert show.inspect_mesh("obj", obj_ok)["ok"]
    assert not show.inspect_mesh("obj", obj_bad)["ok"]


def test_show_clip_unavailable_empty_and_raw_newline(capsys) -> None:
    with mock.patch.object(show, "run_checked", return_value=(False, "", "exit 1: Can't open display")):
        show.cmd_clip([])
    out = capsys.readouterr().out
    assert "RESULT: UNAVAILABLE" in out
    assert "RESULT: SAME" not in out

    with mock.patch.object(show, "run_checked", return_value=(True, "", "")):
        show.cmd_clip([])
    out = capsys.readouterr().out
    assert "RESULT: EMPTY" in out
    assert "RESULT: SAME" not in out

    with mock.patch.object(show, "run_checked", side_effect=[(True, "cube(1);", ""), (True, "cube(1);\n", "")]):
        show.cmd_clip_raw([])
    out = capsys.readouterr().out
    assert "RESULT: DIFFERENT" in out and "trailing newline" in out

    long_txt = "\n".join(f"line {i}" for i in range(1, 51))
    with mock.patch.object(show, "run_checked", return_value=(True, long_txt, "")):
        show.cmd_clip_tail(["5"])
    out = capsys.readouterr().out
    assert "line 50" in out and "earlier lines omitted" in out


# ------------------------------------------------------------------ compare.py PNG, DXF, TRACE, numbers_close
def test_compare_cmp_png_requires_png_format() -> None:
    gold = _make_png(compress_level=9)
    cand_png = _make_png(compress_level=1)
    cand_bmp = _make_bmp()
    assert compare.cmp_png(gold, cand_png)[0] is True
    ok_bmp, detail_bmp = compare.cmp_png(gold, cand_bmp)
    assert ok_bmp is False and "not a PNG" in detail_bmp
    ok_trunc, _ = compare.cmp_png(gold, gold[:32])
    assert ok_trunc is False


def test_compare_dxf_checks_extra_non_polyline_entities() -> None:
    ezdxf = pytest.importorskip("ezdxf")
    pytest.importorskip("shapely")

    def to_bytes(doc) -> bytes:
        s = io.StringIO()
        doc.write(s)
        return s.getvalue().encode("utf-8")

    # Gold: 10x10 square as LWPOLYLINE
    gdoc = ezdxf.new()
    gdoc.modelspace().add_lwpolyline([(0, 0), (10, 0), (10, 10), (0, 10)], close=True)
    gb = to_bytes(gdoc)

    # Same square passes
    cdoc_ok = ezdxf.new()
    cdoc_ok.modelspace().add_lwpolyline([(0, 0), (10, 0), (10, 10), (0, 10)], close=True)
    assert compare.cmp_dxf(gb, to_bytes(cdoc_ok))[0] is True

    # Square + stray LINE fails
    cdoc_line = ezdxf.new()
    cdoc_line.modelspace().add_lwpolyline([(0, 0), (10, 0), (10, 10), (0, 10)], close=True)
    cdoc_line.modelspace().add_line((20, 0), (30, 5))
    ok, det = compare.cmp_dxf(gb, to_bytes(cdoc_line))
    assert ok is False and "unexpected DXF entities" in det

    # Square + stray CIRCLE fails
    cdoc_circle = ezdxf.new()
    cdoc_circle.modelspace().add_lwpolyline([(0, 0), (10, 0), (10, 10), (0, 10)], close=True)
    cdoc_circle.modelspace().add_circle((30, 30), radius=4)
    ok, _ = compare.cmp_dxf(gb, to_bytes(cdoc_circle))
    assert ok is False

    # Square + stray POINT fails
    cdoc_pt = ezdxf.new()
    cdoc_pt.modelspace().add_lwpolyline([(0, 0), (10, 0), (10, 10), (0, 10)], close=True)
    cdoc_pt.modelspace().add_point((50, 50))
    ok, det = compare.cmp_dxf(gb, to_bytes(cdoc_pt))
    assert ok is False and "POINT" in det

    # Valid closed LINE loop equivalent to square passes
    cdoc_lines_sq = ezdxf.new()
    msp = cdoc_lines_sq.modelspace()
    msp.add_line((0, 0), (10, 0))
    msp.add_line((10, 0), (10, 10))
    msp.add_line((10, 10), (0, 10))
    msp.add_line((0, 10), (0, 0))
    assert compare.cmp_dxf(gb, to_bytes(cdoc_lines_sq))[0] is True


def test_compare_trace_preserves_locations_and_numbers_close_strict() -> None:
    # Different source line numbers on TRACE lines must NOT compare equal
    assert not compare.cmp_text(b"TRACE: call at model.scad:12", b"TRACE: call at model.scad:87")[0]
    assert not compare.cmp_text(
        b"TRACE: called by 'assert' in file enclosure.scad, line 67",
        b"TRACE: called by 'assert' in file enclosure.scad, line 12",
    )[0]
    # Non-recursion trace arguments preserved
    assert not compare.cmp_text(
        b"TRACE: call of 'mod_a(n = 1)' in file msg_trace.scad, line 7",
        b"TRACE: call of 'mod_a(n = 2)' in file msg_trace.scad, line 7",
    )[0]
    # Volatile excluded frame count normalized
    assert compare.cmp_text(
        b"TRACE:   *** Excluding 4800 frames ***",
        b"TRACE:   *** Excluding 3912 frames ***",
    )[0]
    # Recursion overflow trace normalizes recursion counter but preserves file & line
    rec_a = (
        b"ERROR: Recursion detected calling module 'r' in file deep.scad, line 1\n"
        b"TRACE: call of 'r(n = 4812)' in file deep.scad, line 1\n"
        b"TRACE:   *** Excluding 4800 frames ***\n"
    )
    rec_b = (
        b"ERROR: Recursion detected calling module 'r' in file deep.scad, line 1\n"
        b"TRACE: call of 'r(n = 3912)' in file deep.scad, line 1\n"
        b"TRACE:   *** Excluding 3900 frames ***\n"
    )
    rec_bad_line = rec_b.replace(b"line 1", b"line 9")
    assert compare.cmp_text(rec_a, rec_b)[0] is True
    assert compare.cmp_text(rec_a, rec_bad_line)[0] is False

    # numbers_close must reject '#' substitution and glued identifiers like F2 vs F02
    assert compare.numbers_close(b"cube(1);", b"cube(#);") is False
    assert compare.numbers_close(b"F2", b"F02") is False
    assert compare.numbers_close(b"-3.8e-17", b"0") is True


# ------------------------------------------------------------------ perf.py gold validation
def test_perf_gold_run_rejects_failure_or_missing_output(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(perf, "GOLD_ROOT", str(tmp_path / "gold"))
    monkeypatch.setattr(perf.nonet, "install", lambda: None)
    scad = tmp_path / "m.scad"
    scad.write_text("cube(1);\n")

    fail_bin = tmp_path / "fail.sh"
    fail_bin.write_text("#!/bin/sh\necho boom >&2\nexit 1\n")
    fail_bin.chmod(0o755)
    with pytest.raises(RuntimeError, match="failed"):
        perf.gold_run(str(fail_bin), "case1", str(scad), ["-o", "{OUT}/x.stl"], ["x.stl"])

    no_out_bin = tmp_path / "no_out.sh"
    no_out_bin.write_text("#!/bin/sh\nexit 0\n")
    no_out_bin.chmod(0o755)
    with pytest.raises(RuntimeError, match="missing/empty"):
        perf.gold_run(str(no_out_bin), "case2", str(scad), ["-o", "{OUT}/x.stl"], ["x.stl"])

    ok_bin = tmp_path / "ok.sh"
    ok_bin.write_text("#!/bin/sh\nprintf 'hello' > \"$3\"\nexit 0\n")
    ok_bin.chmod(0o755)
    rc, best, files = perf.gold_run(str(ok_bin), "case3", str(scad), ["-o", "{OUT}/x.echo"], ["x.echo"])
    assert rc == 0 and best >= 0 and files["x.echo"] == b"hello"


# ------------------------------------------------------------------ gui_grade.py pinned manifest
def test_gui_grade_manifest_validation(tmp_path: Path) -> None:
    g = tmp_path / "gui"
    s = g / "v-start"
    (s / "state").mkdir(parents=True)
    # Missing checkpoints.json raises
    with pytest.raises(RuntimeError, match="missing checkpoints.json"):
        gui_grade.validate_gold_manifest(str(g), ["v-start"], strict_totals=False)
    # Missing artifact raises
    (s / "checkpoints.json").write_text(json.dumps(["state:main.txt"]))
    with pytest.raises(RuntimeError, match="missing gold checkpoint artifact"):
        gui_grade.validate_gold_manifest(str(g), ["v-start"], strict_totals=False)
    # Valid single session passes non-strict, fails strict_totals
    (s / "state" / "main.txt").write_text("ok")
    gui_grade.validate_gold_manifest(str(g), ["v-start"], strict_totals=False)
    with pytest.raises(RuntimeError, match="manifest mismatch"):
        gui_grade.validate_gold_manifest(str(g), ["v-start"], strict_totals=True)


# ------------------------------------------------------------------ replay.py aggregate budget
def test_replay_budget_exceeded_marks_unevaluated(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(replay, "DEADLINE", 0.0)
    master = tmp_path / "master"
    for d in ("data", "examples", "libraries", "gen"):
        (master / d).mkdir(parents=True)
    rec = tmp_path / "rec"
    rec.mkdir()
    case = {
        "group": "budget-test-group",
        "suite": "echo",
        "name": "t",
        "source": "gen",
        "steps": [{"argv": ["-o", "{OUT}/x.echo"]}],
        "record": [{"rc": 0, "files": {}, "stable": {"rc": True, "stdout": True, "files": {}}}],
    }
    args = types.SimpleNamespace(candidate="/bin/false")
    res = replay.run_case(case, str(rec), args, str(master))
    assert len(res) == 1
    assert res[0]["ok"] is False
    assert res[0]["unevaluated"] is True
    assert "budget" in res[0]["checks"]
    assert "messages" not in res[0]["checks"]


# ------------------------------------------------------------------ source.py & clean-room control
def test_source_screening_and_clean_room_partial_control(tmp_path: Path) -> None:
    # Reference key validation
    assert source.is_reference(tmp_path) is False
    (tmp_path / ".reference-key").write_text("wrong-key")
    assert source.is_reference(tmp_path) is False
    # Banned code & Qt polygon set operations
    assert source.banned_use(Path("a.cpp"), b'#include <CGAL/Exact_predicates_inexact_constructions_kernel.h>\n')
    assert source.banned_use(Path("a.cpp"), b"QPainterPath::united(b);")
    assert source.banned_use(Path("a.cpp"), b"// QPainterPath::united(b);\n") is None

    # Clean-room partial control passes prepare_source with zero .reference-key and builds cleanly
    sub = tmp_path / "partial"
    (sub / "src").mkdir(parents=True)
    src_cpp = TASK_ROOT / "solution" / "openscad_partial.cpp"
    (sub / "src" / "main.cpp").write_text(src_cpp.read_text())
    rej, deleted = source.prepare_source(sub)
    assert rej is None and deleted == 0 and not source.is_reference(sub)
    bin_path = sub / "openscad"
    subprocess.run(["c++", "-O2", "-std=c++17", str(sub / "src" / "main.cpp"), "-o", str(bin_path)], check=True)
    p = subprocess.run([str(bin_path), "--version"], capture_output=True, text=True, check=True)
    assert "2026.11-RC1" in p.stderr
    scad = sub / "test.scad"
    scad.write_text('echo("hi", 42);\n')
    out_echo = sub / "out.echo"
    subprocess.run([str(bin_path), str(scad), "-o", str(out_echo)], check=True)
    assert out_echo.read_text().strip() == 'ECHO: "hi", 42'


# ------------------------------------------------------------------ Dockerfile build-jobs script
@pytest.mark.parametrize("dockerfile", [TASK_ROOT / "environment" / "Dockerfile", TASK_ROOT / "tests" / "Dockerfile"])
def test_dockerfile_build_jobs_script(dockerfile: Path, tmp_path: Path) -> None:
    text = dockerfile.read_text()
    assert "Acquire::Retries=5" in text
    assert "--retry 5 --retry-all-errors" in text
    m = re.search(r"RUN (printf '%s\\n'.*?> /usr/local/bin/build-jobs)", text, re.S)
    assert m, f"build-jobs snippet not found in {dockerfile}"
    gen_cmd = m.group(1).replace("\\\n", " ").replace("/usr/local/bin/build-jobs", str(tmp_path / "build-jobs"))
    subprocess.run(["sh", "-c", gen_cmd], check=True)
    script = (tmp_path / "build-jobs").read_text()
    assert "awk '/MemAvailable/{print $2*1024}'" in script

    # Test numeric memory.max, 'max' fallback to /proc/meminfo, and unavailable memory
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    (fake_bin / "nproc").write_text("#!/bin/sh\necho 16\n")
    (fake_bin / "nproc").chmod(0o755)
    env = {**os.environ, "PATH": f"{fake_bin}:{os.environ['PATH']}"}

    def run_variant(cgroup_val: str | None, meminfo_val: str | None) -> str:
        cg = tmp_path / "memory.max"
        mi = tmp_path / "meminfo"
        cg.unlink(missing_ok=True)
        mi.unlink(missing_ok=True)
        if cgroup_val is not None:
            cg.write_text(cgroup_val)
        if meminfo_val is not None:
            mi.write_text(meminfo_val)
        patched = script.replace("/sys/fs/cgroup/memory.max", str(cg)).replace("/proc/meminfo", str(mi))
        p = subprocess.run(["sh", "-c", patched], env=env, capture_output=True, text=True, check=True)
        assert p.stderr.strip() == "", f"unexpected stderr: {p.stderr}"
        return p.stdout.strip()

    assert run_variant("19327352832\n", None) == "6"              # 18 GiB -> 6 jobs
    assert run_variant("max\n", "MemAvailable:   33554432 kB\n") == "10"  # 32 GiB -> 10 jobs
    assert run_variant(None, "MemAvailable:   67108864 kB\n") == "16"     # 64 GiB clamped to nproc=16
    assert run_variant("max\n", None) == "1"                       # unavailable -> 1 job


# ------------------------------------------------------------------ Static hygiene checks
def test_static_hygiene_checks() -> None:
    for toml_path in sorted((CUA_DIR / "sessions").glob("*.toml")):
        first_line = toml_path.read_text().splitlines()[0]
        assert not first_line.startswith("# Generated by"), f"generator header left in {toml_path.name}"
    cua_sh = (CUA_DIR / "cua_stage.sh").read_text()
    assert "SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt" in cua_sh
    assert "--infra-retries 5" in cua_sh
    assert "--rate-limit-backoff-s 180" in cua_sh
    assert "--transient-backoff-s 30" in cua_sh
    assert "-fbdir /var/tmp" not in cua_sh
    task_toml = (TASK_ROOT / "task.toml").read_text()
    assert "harbor_report" not in task_toml
    assert "experiment/" not in task_toml
