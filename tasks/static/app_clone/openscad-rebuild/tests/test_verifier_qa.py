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
import zipfile
from pathlib import Path
from unittest import mock

import pytest
from PIL import Image

TASK_ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = TASK_ROOT / "tests"
VERIFIER_DIR = TESTS_DIR / "verifier"
CUA_DIR = TESTS_DIR / "cua"

sys.path.insert(0, str(VERIFIER_DIR))
import compare
import gui_grade
import perf
import record
import replay
import safeio
import source


def _load_show():
    spec = importlib.util.spec_from_file_location("cua_show", CUA_DIR / "show.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


show = _load_show()
HAS_TRIMESH = importlib.util.find_spec("trimesh") is not None


@pytest.fixture(autouse=True)
def _allow_show_reads_on_root_tmp_path(monkeypatch):
    """When pytest runs as root (e.g. inside Docker preflight), tmp_path sits under 0700
    /tmp/pytest-of-root which UID 10001 cannot traverse. Bypass privilege-dropping inside
    _run_as_submission for unit tests without altering show.SUB_UID or production show.py."""
    if os.geteuid() == 0:
        monkeypatch.setattr(show, "_run_as_submission", lambda fn, *args: fn(*args))


def _make_png(
    size=(64, 64),
    bg=(255, 255, 229),
    fg_box=(16, 16, 48, 48),
    fg_color=(70, 130, 180),
    compress_level=6,
) -> bytes:
    img = Image.new("RGB", size, bg)
    if fg_box is not None:
        px = img.load()
        for x in range(fg_box[0], fg_box[2]):
            for y in range(fg_box[1], fg_box[3]):
                px[x, y] = fg_color
    buf = io.BytesIO()
    img.save(buf, format="PNG", compress_level=compress_level)
    return buf.getvalue()


def _make_bmp(
    size=(64, 64), bg=(255, 255, 229), fg_box=(16, 16, 48, 48), fg_color=(70, 130, 180)
) -> bytes:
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
    for bad in (
        "../ref/secret.txt",
        "nested/../../ref/secret.txt",
        str(secret),
        "ok\x00.txt",
    ):
        data, why, sha = show.read_submission(str(sub), bad)
        assert data is None and sha is None, (
            f"expected rejection for {bad!r}, got {why!r}"
        )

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
    assert rows is not None and any(
        e == "leaf_link.txt" and k == "link" for e, k, _ in rows
    )


def test_show_submission_and_reference_reads_are_separate(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("abc")
    with mock.patch.object(
        show, "_run_as_submission", wraps=show._run_as_submission
    ) as spy:
        data_sub, _, _ = show.read_side("SUBMISSION", str(tmp_path), "a.txt")
        assert data_sub == b"abc"
        assert spy.call_count == 1
        data_ref, _, _ = show.read_side("REFERENCE", str(tmp_path), "a.txt")
        assert data_ref == b"abc"
        assert spy.call_count == 1  # reference read never goes through submission path


# ------------------------------------------------------------------ show.py PNG & mesh & clip
def _make_transparent_png(
    size=(64, 64), bg=(255, 255, 229), fg_box=(16, 16, 48, 48), fg_color=(70, 130, 180)
) -> bytes:
    img = Image.new("RGBA", size, (*bg, 255))
    px = img.load()
    for x in range(fg_box[0], fg_box[2]):
        for y in range(fg_box[1], fg_box[3]):
            px[x, y] = (*fg_color, 255)
    img.putalpha(0)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_apng(
    size=(64, 64), bg=(255, 255, 229), fg_box=(16, 16, 48, 48), fg_color=(70, 130, 180)
) -> bytes:
    f1 = Image.new("RGB", size, bg)
    px = f1.load()
    for x in range(fg_box[0], fg_box[2]):
        for y in range(fg_box[1], fg_box[3]):
            px[x, y] = fg_color
    f2 = Image.new("RGB", size, (10, 10, 10))
    buf = io.BytesIO()
    f1.save(buf, format="PNG", save_all=True, append_images=[f2], duration=100, loop=0)
    return buf.getvalue()


def test_show_png_pixel_comparison() -> None:
    pytest.importorskip("numpy")
    ref_png = _make_png(compress_level=9)
    sub_same_diff_bytes = _make_png(compress_level=1)
    assert ref_png != sub_same_diff_bytes  # different container bytes
    ok, detail, _, _ = show.compare_png_bytes(sub_same_diff_bytes, ref_png)
    assert ok, detail

    # Blank PNG of identical dimensions fails!
    blank_png = _make_png(fg_box=None)
    ok, detail, _, _ = show.compare_png_bytes(blank_png, ref_png)
    assert not ok and "blank" in detail

    # Transparent PNG (alpha=0 over matching RGB) MUST FAIL!
    trans_png = _make_transparent_png()
    ok, detail, _, _ = show.compare_png_bytes(trans_png, ref_png)
    assert not ok, f"transparent PNG unexpectedly passed: {detail}"

    # Multi-frame animated PNG MUST FAIL against static reference!
    apng = _make_apng()
    ok, detail, _, _ = show.compare_png_bytes(apng, ref_png)
    assert not ok and "multi-frame" in detail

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


def _make_cube_stl(size: float = 10.0) -> bytes:
    """Closed outward-wound cube [0, size]^3 as binary STL (12 triangles, area=6*s^2, vol=s^3)."""
    s = size
    v = [
        (0, 0, 0),
        (s, 0, 0),
        (s, s, 0),
        (0, s, 0),
        (0, 0, s),
        (s, 0, s),
        (s, s, s),
        (0, s, s),
    ]
    tris = [
        (0, 2, 1),
        (0, 3, 2),  # z=0 (-z)
        (4, 5, 6),
        (4, 6, 7),  # z=s (+z)
        (0, 1, 5),
        (0, 5, 4),  # y=0 (-y)
        (2, 3, 7),
        (2, 7, 6),  # y=s (+y)
        (0, 4, 7),
        (0, 7, 3),  # x=0 (-x)
        (1, 2, 6),
        (1, 6, 5),  # x=s (+x)
    ]
    out = bytearray(b"cube".ljust(80, b" ") + struct.pack("<I", len(tris)))
    for a, b, c in tris:
        out += struct.pack("<12fH", 0, 0, 0, *v[a], *v[b], *v[c], 0)
    return bytes(out)


def test_show_mesh_validation() -> None:
    cube = _make_cube_stl(10.0)
    info = show.inspect_mesh("stl", cube)
    assert info["ok"] and info["kind"] == "binary STL" and info["faces"] == 12
    assert abs(info["area"] - 600.0) < 1e-3 and abs(info["volume"] - 1000.0) < 1e-3

    # Degenerate 1-triangle mesh spanning exact same bounding box [0..10]^3 MUST FAIL area/volume check!
    degen_tri = struct.pack("<12fH", 0, 0, 1, 0, 0, 0, 10, 10, 10, 10, 0, 0, 0)
    degen_stl = b"fake".ljust(80, b" ") + struct.pack("<I", 1) + degen_tri
    dinfo = show.inspect_mesh("stl", degen_stl)
    assert dinfo["ok"] and dinfo["bounds"] == info["bounds"]
    ok_m, detail_m = show._meshes_match(dinfo, info)
    assert not ok_m and ("area" in detail_m or "volume" in detail_m)

    # Matching cube passes _meshes_match
    ok_same, _ = show._meshes_match(info, info)
    assert ok_same

    # Truncated binary STL fails
    assert not show.inspect_mesh("stl", cube[:-5])["ok"]

    # ASCII STL: proper facet/loop structure passes; bare vertex lines without facet fail
    ascii_ok = (
        b"solid t\n"
        b"  facet normal 0 0 1\n"
        b"    outer loop\n"
        b"      vertex 0 0 0\n"
        b"      vertex 10 0 0\n"
        b"      vertex 0 10 0\n"
        b"    endloop\n"
        b"  endfacet\n"
        b"endsolid t\n"
    )
    ascii_bare = b"solid t\nvertex 0 0 0\nvertex 10 0 0\nvertex 0 10 0\nendsolid t\n"
    assert show.inspect_mesh("stl", ascii_ok)["ok"]
    assert not show.inspect_mesh("stl", ascii_bare)["ok"]

    # Valid OFF and invalid face index OFF
    off_ok = b"OFF\n3 1 0\n0 0 0\n10 0 0\n0 10 0\n3 0 1 2\n"
    off_bad = b"OFF\n3 1 0\n0 0 0\n10 0 0\n0 10 0\n3 0 1 9\n"
    assert show.inspect_mesh("off", off_ok)["ok"]
    assert not show.inspect_mesh("off", off_bad)["ok"]

    # Valid OBJ (with tabs and comments), out-of-range OBJ, and bad face sub-index (1/abc)
    obj_ok = (
        b"# comment\nv\t0 0 0\nv 10\t0 0\nv 0 10 0\nvn 0 0 1\n"
        b"f\t1//1 2//1 3//1 # inline\n"
    )
    obj_bad = b"v 0 0 0\nv 10 0 0\nv 0 10 0\nf 1 2 5\n"
    obj_bad_tok = b"v 0 0 0\nv 10 0 0\nv 0 10 0\nf 1/abc 2 3\n"
    assert show.inspect_mesh("obj", obj_ok)["ok"]
    assert not show.inspect_mesh("obj", obj_bad)["ok"]
    assert not show.inspect_mesh("obj", obj_bad_tok)["ok"]


def test_show_json_semantic_comparison(tmp_path: Path, capsys, monkeypatch) -> None:
    sub = tmp_path / "sub"
    ref = tmp_path / "ref"
    sub.mkdir()
    ref.mkdir()
    (sub / "enclosure.json").write_text(
        '{"parameterSets":{"s1":{"b":2,"a":1}},"fileFormatVersion":"1"}\n'
    )
    (ref / "enclosure.json").write_text(
        '{\n  "fileFormatVersion": "1",\n  "parameterSets": {\n    "s1": {\n      "a": 1,\n      "b": 2\n    }\n  }\n}\n'
    )
    monkeypatch.setattr(
        show,
        "SIDES",
        (
            ("SUBMISSION", str(sub), str(sub), ":2"),
            ("REFERENCE", str(ref), str(ref), ":3"),
        ),
    )
    show.cmd_file(["enclosure.json"])
    out = capsys.readouterr().out
    assert "RESULT: SAME (equivalent JSON)" in out

    # Strict bool vs int check: true != 1 and false != 0
    (sub / "bools.json").write_text('{"flag": 1}\n')
    (ref / "bools.json").write_text('{"flag": true}\n')
    show.cmd_file(["bools.json"])
    out = capsys.readouterr().out
    assert "RESULT: DIFFERENT (JSON values differ)" in out

    (sub / "enclosure.json").write_text(
        '{"parameterSets":{"s1":{"b":9,"a":1}},"fileFormatVersion":"1"}\n'
    )
    show.cmd_file(["enclosure.json"])
    out = capsys.readouterr().out
    assert "RESULT: DIFFERENT (JSON values differ)" in out


def test_show_titles_clip_tail_and_zip_3mf(tmp_path: Path, capsys, monkeypatch) -> None:
    # cmd_titles: clean empty windows on both sides -> SAME; X display error -> UNAVAILABLE
    with mock.patch.object(show, "run_checked", return_value=(False, "", "exit 1")):
        show.cmd_titles([])
    out = capsys.readouterr().out
    assert "RESULT: SAME (no visible window on either side)" in out

    with mock.patch.object(
        show, "run_checked", return_value=(False, "", "exit 1: Can't open display")
    ):
        show.cmd_titles([])
    out = capsys.readouterr().out
    assert "RESULT: UNAVAILABLE" in out

    # cmd_clip_tail: differing omitted history + identical last 3 lines -> SAME!
    sub_hist = "old sub error\nECHO: ok1\nECHO: ok2\nECHO: ok3\n"
    ref_hist = "different earlier line A\ndifferent earlier line B\nECHO: ok1\nECHO: ok2\nECHO: ok3\n"
    with mock.patch.object(
        show, "run_checked", side_effect=[(True, sub_hist, ""), (True, ref_hist, "")]
    ):
        show.cmd_clip_tail(["3"])
    out = capsys.readouterr().out
    assert "RESULT: SAME" in out and "omitted" in out

    # cmd_zip on 3MF prints unit and ignores volatile UUIDs
    sub, ref = tmp_path / "sub", tmp_path / "ref"
    sub.mkdir()
    ref.mkdir()
    ns = (
        'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
        'xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06"'
    )
    m1 = f'<model {ns} unit="inch" p:UUID="11111111-1111-1111-1111-111111111111"><resources/></model>'
    m2 = f'<model {ns} unit="inch" p:UUID="22222222-2222-2222-2222-222222222222"><resources/></model>'
    _ct_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
        "</Types>"
    )
    _rels_xml_box = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Target="/3D/3dmodel.model" Id="rel0" '
        'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>'
        "</Relationships>"
    )
    for d, body in ((sub, m1), (ref, m2)):
        with zipfile.ZipFile(d / "box.3mf", "w") as z:
            z.writestr("[Content_Types].xml", _ct_xml)
            z.writestr("_rels/.rels", _rels_xml_box)
            z.writestr("3D/3dmodel.model", body)
    monkeypatch.setattr(
        show,
        "SIDES",
        (
            ("SUBMISSION", str(sub), str(sub), ":2"),
            ("REFERENCE", str(ref), str(ref), ":3"),
        ),
    )
    show.cmd_zip(["box.3mf", "3D/3dmodel.model", "10"])
    out = capsys.readouterr().out
    assert "unit: inch" in out and "RESULT: SAME" in out


def test_show_clip_unavailable_empty_noise_and_raw_newline(capsys) -> None:
    with mock.patch.object(
        show, "run_checked", return_value=(False, "", "exit 1: Can't open display")
    ):
        show.cmd_clip([])
    out = capsys.readouterr().out
    assert "RESULT: UNAVAILABLE" in out
    assert "RESULT: SAME" not in out

    with mock.patch.object(show, "run_checked", return_value=(True, "", "")):
        show.cmd_clip([])
    out = capsys.readouterr().out
    assert "RESULT: EMPTY" in out
    assert "RESULT: SAME" not in out

    # Noise-only clipboards must report EMPTY after stripping, not SAME
    noise = "Total rendering time: 0:00:01.000\nRendering finished.\n"
    with mock.patch.object(show, "run_checked", return_value=(True, noise, "")):
        show.cmd_clip([])
    out = capsys.readouterr().out
    assert "RESULT: EMPTY" in out and "RESULT: SAME" not in out

    with mock.patch.object(
        show,
        "run_checked",
        side_effect=[(True, "cube(1);", ""), (True, "cube(1);\n", "")],
    ):
        show.cmd_clip_raw([])
    out = capsys.readouterr().out
    assert "RESULT: DIFFERENT" in out and "trailing newline" in out

    long_txt = "\n".join(f"line {i}" for i in range(1, 51))
    with mock.patch.object(show, "run_checked", return_value=(True, long_txt, "")):
        show.cmd_clip_tail(["5"])
    out = capsys.readouterr().out
    assert "line 50" in out and "omitted 45 and 45 earlier lines" in out


def test_show_procs_excludes_zombies_and_session_helpers(capsys) -> None:
    # Zombies (Z/Zs/X) and session daemons (dbus-launch, dbus-daemon, at-spi) are ignored symmetrically,
    # while live non-openscad submission processes ARE still counted.
    ps_dead_and_dbus = (
        "  101 10001 Z    openscad        [openscad] <defunct>\n"
        "  102 10001 Zs   dbus-daemon     [dbus-daemon] <defunct>\n"
        "  103 10001 S    dbus-launch     /usr/bin/dbus-launch --exit-with-session\n"
        "  104 10001 Ss   dbus-daemon     /usr/bin/dbus-daemon --fork --print-pid\n"
        "  105     0 Z    openscad        /opt/gold/bin/openscad solid.scad"
    )
    assert show.count_live_app_procs(ps_dead_and_dbus, 10001) == (0, 0)

    ps_both_live = (
        ps_dead_and_dbus
        + "\n  201 10001 Sl   python3         /usr/bin/python3 /app/rebuild/main.py solid.scad\n"
        + "  202     0 Sl   openscad        /opt/gold/bin/openscad solid.scad\n"
    )
    assert show.count_live_app_procs(ps_both_live, 10001) == (1, 1)

    with mock.patch.object(
        show, "run_checked", return_value=(True, ps_dead_and_dbus, "")
    ):
        show.cmd_procs([])
    out = capsys.readouterr().out
    assert "SUBMISSION: 0 process(es)" in out
    assert "REFERENCE: 0 process(es)" in out
    assert "RESULT: SAME (process counts)" in out

    with mock.patch.object(show, "run_checked", return_value=(True, ps_both_live, "")):
        show.cmd_procs([])
    out = capsys.readouterr().out
    assert "SUBMISSION: 1 process(es)" in out
    assert "REFERENCE: 1 process(es)" in out
    assert "RESULT: SAME (process counts)" in out


# ------------------------------------------------------------------ compare.py PNG, DXF, TRACE, numbers_close
def test_compare_cmp_png_requires_png_format() -> None:
    pytest.importorskip("numpy")
    gold = _make_png(compress_level=9)
    cand_png = _make_png(compress_level=1)
    cand_bmp = _make_bmp()
    assert compare.cmp_png(gold, cand_png)[0] is True
    ok_bmp, detail_bmp = compare.cmp_png(gold, cand_bmp)
    assert ok_bmp is False and "not a PNG" in detail_bmp
    ok_trunc, _ = compare.cmp_png(gold, gold[:32])
    assert ok_trunc is False
    # Transparent PNG (alpha=0) and 2-frame animated PNG MUST FAIL
    assert compare.cmp_png(gold, _make_transparent_png())[0] is False
    ok_apng, det_apng = compare.cmp_png(gold, _make_apng())
    assert ok_apng is False and "multi-frame" in det_apng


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
    cdoc_ok.modelspace().add_lwpolyline(
        [(0, 0), (10, 0), (10, 10), (0, 10)], close=True
    )
    assert compare.cmp_dxf(gb, to_bytes(cdoc_ok))[0] is True

    # Square + stray LINE fails
    cdoc_line = ezdxf.new()
    cdoc_line.modelspace().add_lwpolyline(
        [(0, 0), (10, 0), (10, 10), (0, 10)], close=True
    )
    cdoc_line.modelspace().add_line((20, 0), (30, 5))
    ok, det = compare.cmp_dxf(gb, to_bytes(cdoc_line))
    assert ok is False and "unexpected DXF entities" in det

    # Square + stray CIRCLE fails
    cdoc_circle = ezdxf.new()
    cdoc_circle.modelspace().add_lwpolyline(
        [(0, 0), (10, 0), (10, 10), (0, 10)], close=True
    )
    cdoc_circle.modelspace().add_circle((30, 30), radius=4)
    ok, _ = compare.cmp_dxf(gb, to_bytes(cdoc_circle))
    assert ok is False

    # Square + stray POINT fails
    cdoc_pt = ezdxf.new()
    cdoc_pt.modelspace().add_lwpolyline(
        [(0, 0), (10, 0), (10, 10), (0, 10)], close=True
    )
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

    # REGRESSION: 10x10 square with 4x4 hole as LWPOLYLINE vs LINE segments MUST preserve hole (area=84)
    def add_rect_lines(msp_, x0, y0, x1, y1):
        msp_.add_line((x0, y0), (x1, y0))
        msp_.add_line((x1, y0), (x1, y1))
        msp_.add_line((x1, y1), (x0, y1))
        msp_.add_line((x0, y1), (x0, y0))

    ghole = ezdxf.new()
    ghole.modelspace().add_lwpolyline([(0, 0), (10, 0), (10, 10), (0, 10)], close=True)
    ghole.modelspace().add_lwpolyline([(3, 3), (7, 3), (7, 7), (3, 7)], close=True)
    ghole_b = to_bytes(ghole)

    chole_lines = ezdxf.new()
    add_rect_lines(chole_lines.modelspace(), 0, 0, 10, 10)
    add_rect_lines(chole_lines.modelspace(), 3, 3, 7, 7)
    chole_b = to_bytes(chole_lines)
    geom_l, extras_l = compare.dxf_extract(chole_b)
    assert extras_l == {} and abs(geom_l.area - 84.0) < 1e-6
    assert compare.cmp_dxf(ghole_b, chole_b)[0] is True
    # Solid 10x10 without hole must FAIL against holed gold
    assert compare.cmp_dxf(ghole_b, to_bytes(cdoc_lines_sq))[0] is False

    # Nested island: 10x10 outer + 4x4 hole + 2x2 island inside hole (area = 84 + 4 = 88)
    gisland = ezdxf.new()
    gisland.modelspace().add_lwpolyline(
        [(0, 0), (10, 0), (10, 10), (0, 10)], close=True
    )
    gisland.modelspace().add_lwpolyline([(3, 3), (7, 3), (7, 7), (3, 7)], close=True)
    gisland.modelspace().add_lwpolyline([(4, 4), (6, 4), (6, 6), (4, 6)], close=True)
    cisland_lines = ezdxf.new()
    add_rect_lines(cisland_lines.modelspace(), 0, 0, 10, 10)
    add_rect_lines(cisland_lines.modelspace(), 3, 3, 7, 7)
    add_rect_lines(cisland_lines.modelspace(), 4, 4, 6, 6)
    geom_i, extras_i = compare.dxf_extract(to_bytes(cisland_lines))
    assert extras_i == {} and abs(geom_i.area - 88.0) < 1e-6
    assert compare.cmp_dxf(to_bytes(gisland), to_bytes(cisland_lines))[0] is True


def test_compare_trace_preserves_locations_and_numbers_close_strict() -> None:
    # Different source line numbers on TRACE lines must NOT compare equal
    assert not compare.cmp_text(
        b"TRACE: call at model.scad:12", b"TRACE: call at model.scad:87"
    )[0]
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
def test_perf_gold_run_rejects_failure_or_missing_output(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr(perf, "GOLD_ROOT", str(tmp_path / "gold"))
    monkeypatch.setattr(perf.nonet, "install", lambda: None)
    scad = tmp_path / "m.scad"
    scad.write_text("cube(1);\n")

    fail_bin = tmp_path / "fail.sh"
    fail_bin.write_text("#!/bin/sh\necho boom >&2\nexit 1\n")
    fail_bin.chmod(0o755)
    with pytest.raises(RuntimeError, match="failed"):
        perf.gold_run(
            str(fail_bin), "case1", str(scad), ["-o", "{OUT}/x.stl"], ["x.stl"]
        )

    no_out_bin = tmp_path / "no_out.sh"
    no_out_bin.write_text("#!/bin/sh\nexit 0\n")
    no_out_bin.chmod(0o755)
    with pytest.raises(RuntimeError, match="missing/empty"):
        perf.gold_run(
            str(no_out_bin), "case2", str(scad), ["-o", "{OUT}/x.stl"], ["x.stl"]
        )

    ok_bin = tmp_path / "ok.sh"
    ok_bin.write_text("#!/bin/sh\nprintf 'hello' > \"$3\"\nexit 0\n")
    ok_bin.chmod(0o755)
    rc, best, files = perf.gold_run(
        str(ok_bin), "case3", str(scad), ["-o", "{OUT}/x.echo"], ["x.echo"]
    )
    assert rc == 0 and best >= 0 and files["x.echo"] == b"hello"


def test_perf_cand_run_handles_chmod_000_output_dir(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr(perf, "ROOT", str(tmp_path / "perf-root"))
    monkeypatch.setattr(perf.nonet, "install", lambda: None)
    scad = tmp_path / "m.scad"
    scad.write_text("cube(1);\n")
    chmod_bin = tmp_path / "chmod0.sh"
    chmod_bin.write_text("#!/bin/sh\nchmod 000 .\nexit 0\n")
    chmod_bin.chmod(0o755)
    try:
        rc, _t, files = perf.cand_run(
            str(chmod_bin), "case0", str(scad), [], ["x.stl"], 10.0
        )
        assert rc == 0 and files == {"x.stl": None}
    finally:
        out_dir = tmp_path / "perf-root" / "case0" / "out"
        if out_dir.exists():
            out_dir.chmod(0o755)


def test_safeio_fifo_nonblocking_and_oversized_cap(tmp_path: Path) -> None:
    # Verify JSON+base64 IPC round-trip (zero pickle)
    sample = {"a": b"\x00\xffhi", "b": (1, "x", None)}
    assert (
        safeio._decode_ipc(json.loads(json.dumps(safeio._encode_ipc(sample)))) == sample
    )

    fifo = tmp_path / "trap.fifo"
    os.mkfifo(fifo)
    # Must NOT block on FIFO for read or write
    res = safeio.read_files([str(fifo)])
    assert res[str(fifo)] is None
    with pytest.raises(OSError):
        safeio.write_files([(str(fifo), b"nope")])

    # Oversized per-file cap and aggregate max_total cap
    small = tmp_path / "small.bin"
    big = tmp_path / "big.bin"
    small.write_bytes(b"a" * 512)
    big.write_bytes(b"b" * 2048)
    got = safeio.read_files([str(small), str(big)], limit=1024)
    assert got[str(small)] == b"a" * 512
    assert got[str(big)] is None

    f1, f2, f3 = tmp_path / "f1.bin", tmp_path / "f2.bin", tmp_path / "f3.bin"
    for f in (f1, f2, f3):
        f.write_bytes(b"x" * 600)
    got_tot = safeio.read_files([str(f1), str(f2), str(f3)], limit=1024, max_total=1500)
    assert got_tot[str(f1)] == b"x" * 600
    assert got_tot[str(f2)] == b"x" * 600
    assert got_tot[str(f3)] is None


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


def test_gui_grade_budget_exceeded_skips_cleanly(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(gui_grade, "DEADLINE", 0.0)
    g = tmp_path / "gui"
    s = g / "v-start"
    (s / "state").mkdir(parents=True)
    (s / "state" / "main.txt").write_text("ok")
    (s / "checkpoints.json").write_text(json.dumps(["state:main.txt", "settings"]))
    args = types.SimpleNamespace(
        gold=str(g),
        out_dir=str(tmp_path / "out"),
        candidate="/bin/false",
        gen=str(tmp_path),
    )
    r = gui_grade.grade("v-start", args, ":40")
    assert r["unevaluated"] is True
    assert r["passed"] == 0 and r["total"] == 2
    assert r["status"] == "budget exceeded"

    # normalise_state normalizes tessellation-dependent Vertices / Facets in console captures
    c1 = gui_grade.normalise_state(
        "s",
        "console-render.txt",
        b"Top level object is a 3D object:\n   Vertices: 1424\n   Facets: 2852\n",
    )
    c2 = gui_grade.normalise_state(
        "s",
        "console-render.txt",
        b"Top level object is a 3D object:\n   Vertices: 1421\n   Facets: 2846\n",
    )
    assert c1 == c2 and b"Vertices: N" in c1 and b"Facets: N" in c1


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
        "record": [
            {"rc": 0, "files": {}, "stable": {"rc": True, "stdout": True, "files": {}}}
        ],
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
    # Banned code & Qt polygon set operations:
    # - Real #include at line start is caught; string literals & raw strings are NOT false positives
    assert source.banned_use(
        Path("a.cpp"),
        b"#include <CGAL/Exact_predicates_inexact_constructions_kernel.h>\n",
    )
    assert (
        source.banned_use(
            Path("a.cpp"), b'const char *s = "#include <CGAL/example.h>";\n'
        )
        is None
    )
    assert (
        source.banned_use(
            Path("a.cpp"), b'const char *r = R"(\n#include <CGAL/example.h>\n)";\n'
        )
        is None
    )
    # - Legitimate Qt GUI C++ mixing QPainterPath::addRoundedRect + QRect::intersected MUST NOT false-positive!
    legit_qt = b"QPainterPath p; p.addRoundedRect(0,0,10,10,2,2); QRect a, b; auto c = a.intersected(b);\n"
    assert source.banned_use(Path("gui.cpp"), legit_qt) is None
    # - Qualified C++ Qt polygon set ops and interpreted Python member calls are caught
    assert source.banned_use(Path("a.cpp"), b"QPainterPath::united(b);")
    assert source.banned_use(
        Path("a.py"),
        b"from PyQt6.QtGui import QPainterPath\np = QPainterPath()\nr = p.united(q)\n",
    )
    assert source.banned_use(Path("a.cpp"), b"// QPainterPath::united(b);\n") is None

    # Custom extension (.inc) with banned include is caught by prepare_source
    bad_ext = tmp_path / "bad_ext"
    bad_ext.mkdir()
    (bad_ext / "geom.inc").write_text("#include <CGAL/Surface_mesh.h>\n")
    rej_ext, _ = source.prepare_source(bad_ext)
    assert rej_ext is not None and "third-party geometry library" in rej_ext

    # Post-build ELF symbol screening catches Qt polygon set ops, operators, simplified, & GLU (mangled & demangled)
    assert source.screen_symbols_text(
        "                 U QPainterPath::united(QPainterPath const&) const\n"
    )
    assert source.screen_symbols_text(
        "                 U QPainterPath::operator|(QPainterPath const&) const\n"
    )
    assert source.screen_symbols_text(
        "                 U QPainterPath::simplified() const\n"
    )
    assert source.screen_symbols_text(
        "                 U _ZNK9QPolygonF10subtractedERKS_\n"
    )
    assert source.screen_symbols_text("                 U _ZNK12QPainterPathorERKS_\n")
    assert source.screen_symbols_text("                 U _ZN12QPainterPathmIERKS_\n")
    assert source.screen_symbols_text(
        "                 U _ZNK12QPainterPath10simplifiedEv\n"
    )
    assert source.screen_symbols_text("                 U gluNewTess\n")
    assert (
        source.screen_symbols_text(
            "                 U QPainter::drawLine(int, int, int, int)\n"
        )
        is None
    )

    # _elf_undefined_symbols combines nm -D -u -C, readelf -Ws, and nm -u -C unconditionally (no short-circuit)
    seen_cmds: list[list[str]] = []

    def fake_sym_run(cmd, **_kw):
        seen_cmds.append(cmd)
        return types.SimpleNamespace(returncode=0, stdout=f"out-{cmd[0]}\n")

    with mock.patch.object(source.subprocess, "run", side_effect=fake_sym_run):
        combined = source._elf_undefined_symbols(Path("/fake/bin"))
    assert len(seen_cmds) == 3 and "out-nm" in combined and "out-readelf" in combined

    # Clean-room partial control passes prepare_source with zero .reference-key and builds cleanly
    sub = tmp_path / "partial"
    (sub / "src").mkdir(parents=True)
    src_cpp = TASK_ROOT / "solution" / "openscad_partial.cpp"
    (sub / "src" / "main.cpp").write_text(src_cpp.read_text())
    rej, deleted = source.prepare_source(sub)
    assert rej is None and deleted == 0 and not source.is_reference(sub)
    import shutil

    if shutil.which("c++") is not None:
        bin_path = sub / "openscad"
        subprocess.run(
            [
                "c++",
                "-O2",
                "-std=c++17",
                str(sub / "src" / "main.cpp"),
                "-o",
                str(bin_path),
            ],
            check=True,
        )
        p = subprocess.run(
            [str(bin_path), "--version"], capture_output=True, text=True, check=True
        )
        assert "2026.11-RC1" in p.stderr
        scad = sub / "test.scad"
        scad.write_text('echo("hi", 42);\n')
        out_echo = sub / "out.echo"
        subprocess.run([str(bin_path), str(scad), "-o", str(out_echo)], check=True)
        assert out_echo.read_text().strip() == 'ECHO: "hi", 42'


# ------------------------------------------------------------------ Dockerfile & solve.sh build-jobs script
@pytest.mark.parametrize(
    "dockerfile",
    [TASK_ROOT / "environment" / "Dockerfile", TASK_ROOT / "tests" / "Dockerfile"],
)
def test_dockerfile_build_jobs_script(dockerfile: Path, tmp_path: Path) -> None:
    text = dockerfile.read_text()
    assert "Acquire::Retries=5" in text
    if dockerfile.parent.name == "environment":
        assert "--retry 5 --retry-all-errors" in text
    else:
        assert "manual.zip" not in text
    m = re.search(
        r"RUN (printf '%s\\n'.*?> /usr/local/bin/build-jobs)", text, re.DOTALL
    )
    assert m, f"build-jobs snippet not found in {dockerfile}"
    gen_cmd = (
        m.group(1)
        .replace("\\\n", " ")
        .replace("/usr/local/bin/build-jobs", str(tmp_path / "build-jobs"))
    )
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
        patched = script.replace("/sys/fs/cgroup/memory.max", str(cg)).replace(
            "/proc/meminfo", str(mi)
        )
        p = subprocess.run(
            ["sh", "-c", patched], env=env, capture_output=True, text=True, check=True
        )
        assert p.stderr.strip() == "", f"unexpected stderr: {p.stderr}"
        return p.stdout.strip()

    assert run_variant("19327352832\n", None) == "6"  # 18 GiB -> 6 jobs
    assert (
        run_variant("max\n", "MemAvailable:   33554432 kB\n") == "10"
    )  # 32 GiB -> 10 jobs
    assert (
        run_variant(None, "MemAvailable:   67108864 kB\n") == "16"
    )  # 64 GiB clamped to nproc=16
    assert run_variant("max\n", None) == "1"  # unavailable -> 1 job


# ------------------------------------------------------------------ Static hygiene checks
def test_static_hygiene_checks() -> None:
    for toml_path in sorted((CUA_DIR / "sessions").glob("*.toml")):
        text = toml_path.read_text()
        assert not text.splitlines()[0].startswith("# Generated by"), (
            f"generator header left in {toml_path.name}"
        )
    # Verify rubric.json & regenerated TOMLs have no setup/check contradictions
    s01 = (
        CUA_DIR / "sessions" / "01-main-window-preview-render-view-controls.toml"
    ).read_text()
    assert "show clip-raw" in s01
    s02 = (CUA_DIR / "sessions" / "02-editor.toml").read_text()
    assert (
        "show clip-raw 80" in s02
        and "show clip`" not in s02
        and "immediately after `2`" in s02
    )
    s03 = (CUA_DIR / "sessions" / "03-errors.toml").read_text()
    assert "repopulate the Error Log" in s03
    s04 = (CUA_DIR / "sessions" / "04-design-from-scratch.toml").read_text()
    assert "/cua/bin/show titles" in s04
    assert "Home" in s04 and "End" in s04
    assert "Triangles" in s04
    s06 = (CUA_DIR / "sessions" / "06-export.toml").read_text()
    assert "show png" in s06 and "and a round trip" not in s06 and "STL (ascii)" in s06
    s08 = (CUA_DIR / "sessions" / "08-files-tabs.toml").read_text()
    assert (
        "at least two tabs" in s08
        and "Save All" in s08
        and "Automatic Reload and Preview" in s08
    )
    s09 = (
        CUA_DIR / "sessions" / "09-design-windows-measurement-heavy-render.toml"
    ).read_text()
    assert "show clip-raw 80" in s09 and "Measure >" not in s09
    assert "(vertex and facet counts may differ)" in s09
    assert "View > View All" in s09

    # Zero pickle in safeio.py and show.py; zero pkill inside parallel replay.py; ProcessPoolExecutor in gui_grade.py
    assert "import pickle" not in (VERIFIER_DIR / "safeio.py").read_text()
    assert "import pickle" not in (CUA_DIR / "show.py").read_text()
    assert "pkill" not in (VERIFIER_DIR / "replay.py").read_text()
    gui_src = (VERIFIER_DIR / "gui_grade.py").read_text()
    assert "ProcessPoolExecutor" in gui_src and "ThreadPoolExecutor" not in gui_src

    # tests/Dockerfile: set -eux before pip install, verifier venvs root-only, worker UIDs created
    tests_df = (TESTS_DIR / "Dockerfile").read_text()
    assert tests_df.index("set -eux;") < tests_df.index("pip install --no-cache-dir")
    assert "/opt/cmp" in tests_df and "/opt/cua-venv" in tests_df
    assert "chmod -R go-rwx /tests /data /opt/gold /opt/cmp /opt/cua-venv" in tests_df
    assert "subw$i" in tests_df

    cua_sh = (CUA_DIR / "cua_stage.sh").read_text()
    assert "/usr/bin/python3 -I /cua/bin/nonet.py" in cua_sh
    assert "/opt/cmp/bin/python" not in cua_sh
    assert "--block-pattern '/data/openscad-tests::" in cua_sh
    assert "--block-pattern '/tests/::" in cua_sh
    assert "SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt" in cua_sh
    assert "--infra-retries 5" in cua_sh
    assert "--rate-limit-backoff-s 180" in cua_sh
    assert "--transient-backoff-s 30" in cua_sh
    assert "-fbdir /var/tmp" not in cua_sh
    assert "/tmp/xvfb1.log" not in cua_sh and "/tmp/xephyr" not in cua_sh
    assert "/cua/x/xvfb1.log" in cua_sh and "/cua/x/xephyr" in cua_sh
    assert "rm -rf /tmp/.X1-lock" in cua_sh and "rm -rf /tmp/.X2-lock" in cua_sh

    solve_sh = (TASK_ROOT / "solution" / "solve.sh").read_text()
    assert 'case "$m" in ""|*[!0-9]*)' in solve_sh

    task_toml = (TASK_ROOT / "task.toml").read_text()
    assert "harbor_report" not in task_toml
    assert "experiment/" not in task_toml

    # instruction.md: only OpenSCAD's literal 'Preferences' dialog contains 'reference'
    instr = (TASK_ROOT / "instruction.md").read_text()
    hits = [w for w in re.findall(r"[A-Za-z]+", instr) if "reference" in w.lower()]
    assert all(w == "Preferences" for w in hits), (
        f"unexpected 'reference' words in instruction.md: {hits}"
    )


def test_comment_obfuscated_include_and_fail_closed_snapshot() -> None:
    import source

    assert (
        source.banned_use(Path("a.cpp"), b'/* */ #include "boost/geometry.hpp"\n')
        is not None
    )
    assert (
        source.banned_use(Path("a.cpp"), b'#include /* */ "boost/geometry.hpp"\n')
        is not None
    )
    assert (
        source.banned_use(Path("a.cpp"), b'#\\\ninclude "boost/geometry.hpp"\n')
        is not None
    )
    assert (
        source.banned_use(
            Path("a.cpp"),
            b"int x = 1; /* multi\nline */ #include <CGAL/Surface_mesh.h>\n",
        )
        is not None
    )
    assert (
        source.banned_use(
            Path("a.cpp"),
            b'int x = 1; /* multi\nline */#include "boost/geometry.hpp"\n',
        )
        is not None
    )
    assert (
        source.banned_use(
            Path("a.cpp"),
            b"/* multi\n#include <CGAL/Surface_mesh.h>\nline */\nint x = 1;\n",
        )
        is None
    )
    assert (
        source.banned_use(
            Path("a.cpp"), b'const char* s = "#include <boost/geometry.hpp>";\n'
        )
        is None
    )

    replay_src = (VERIFIER_DIR / "replay.py").read_text()
    assert 'checks["snapshot"] = (False, after_err)' in replay_src
    assert 'checks["no-extra-files"] = (False, after_err)' in replay_src


def test_show_clip_normalizes_mesh_counts(capsys) -> None:
    sub_console = (
        "Top level object is a 3D object:\n"
        "   Simple: yes\n"
        "   Vertices: 1424\n"
        "   Facets: 2852\n"
        "Total rendering time: 0:00:01.200\n"
    )
    ref_console = (
        "Top level object is a 3D object:\n"
        "   Simple: yes\n"
        "   Vertices: 1421\n"
        "   Facets: 2846\n"
        "Total rendering time: 0:00:00.800\n"
    )
    sub_norm, sub_drop = show.as_compared(sub_console)
    ref_norm, ref_drop = show.as_compared(ref_console)
    assert sub_norm == ref_norm and sub_drop == 1 and ref_drop == 1
    assert "Vertices: N" in sub_norm and "Facets: N" in sub_norm

    with mock.patch.object(
        show,
        "run_checked",
        side_effect=[(True, sub_console, ""), (True, ref_console, "")],
    ):
        show.cmd_clip([])
    out = capsys.readouterr().out
    assert "RESULT: SAME" in out

    with mock.patch.object(
        show,
        "run_checked",
        side_effect=[(True, "old\n" + sub_console, ""), (True, ref_console, "")],
    ):
        show.cmd_clip_tail(["4"])
    out = capsys.readouterr().out
    assert "RESULT: SAME" in out

    # Non-count differences (e.g. Simple: no vs yes) must still fail
    bad_console = sub_console.replace("Simple: yes", "Simple: no")
    with mock.patch.object(
        show,
        "run_checked",
        side_effect=[(True, bad_console, ""), (True, ref_console, "")],
    ):
        show.cmd_clip([])
    out = capsys.readouterr().out
    assert "RESULT: DIFFERENT" in out

    # clip-raw preserves exact text without masking Vertices/Facets
    with mock.patch.object(
        show,
        "run_checked",
        side_effect=[(True, sub_console, ""), (True, ref_console, "")],
    ):
        show.cmd_clip_raw([])
    out = capsys.readouterr().out
    assert "RESULT: DIFFERENT" in out


def test_timeout_budgets_and_headroom() -> None:
    import tomllib

    spec = importlib.util.spec_from_file_location(
        "openscad_verify", TESTS_DIR / "verify.py"
    )
    assert spec and spec.loader
    verify_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(verify_mod)

    cfg = tomllib.loads((TASK_ROOT / "task.toml").read_text())
    total_platform = (
        cfg["agent"]["timeout_sec"]
        + cfg["environment"]["build_timeout_sec"]
        + cfg["verifier"]["timeout_sec"]
    )
    assert total_platform <= 23 * 3600, f"exceeds 23h platform cap: {total_platform}s"

    assert verify_mod.VERIFIER_BUDGET <= cfg["verifier"]["timeout_sec"] - 600
    assert verify_mod.REPLAY_TIMEOUT - replay.REPLAY_BUDGET >= 600
    assert verify_mod.GUI_TIMEOUT - gui_grade.GUI_BUDGET >= 600
    assert verify_mod.PERF_TIMEOUT - perf.PERF_BUDGET >= 600
    assert verify_mod.CUA_TIMEOUT >= 18000
    stage_sh = (TASK_ROOT / "tests/cua/cua_stage.sh").read_text()
    assert "--defect-reruns" not in stage_sh
    assert "--evidence-reruns 1" in stage_sh


def test_gui_grade_process_pool_execution(tmp_path: Path, monkeypatch) -> None:
    import pickle

    assert pickle.loads(pickle.dumps(gui_grade.grade)) is gui_grade.grade
    g = tmp_path / "gui"
    s = g / "v-start"
    (s / "state").mkdir(parents=True)
    (s / "state" / "main.txt").write_text("ok")
    (s / "checkpoints.json").write_text(json.dumps(["state:main.txt"]))
    out_dir = tmp_path / "out"
    monkeypatch.setattr(gui_grade, "GUI_BUDGET", -10)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "gui_grade.py",
            str(g),
            "/bin/false",
            str(out_dir),
            "--gen",
            str(tmp_path),
            "--sessions",
            "v-start",
            "--jobs",
            "2",
        ],
    )
    gui_grade.main()
    result = json.loads((out_dir / "gui.json").read_text())
    assert result["total"] == 1 and result["passed"] == 0
    assert result["unevaluated_budget_sessions"] == 1
    assert result["sessions"][0]["status"] == "budget exceeded"


# ------------------------------------------------------------------ QA hardening regressions
def test_show_console_cache_and_triangles_normalization() -> None:
    sub = (
        "WARNING: x\n"
        "Used file cache size: 1 files\n"
        "Top level object is a 3D PolySet:\n"
        "   Convex: no\n"
        "   Triangles: 62\n"
    )
    ref = (
        "WARNING: x\n"
        "Top level object is a 3D PolySet:\n"
        "   Convex: no\n"
        "   Triangles: 60\n"
    )
    sn, sd = show.as_compared(sub)
    rn, rd = show.as_compared(ref)
    assert sn == rn and sd == 1 and rd == 0
    assert "Triangles: N" in sn and "Used file cache size" not in sn

    # gui_grade.normalise_state matches the exact same normalization
    g1 = gui_grade.normalise_state("s", "console-1.txt", sub.encode())
    g2 = gui_grade.normalise_state("s", "console-1.txt", ref.encode())
    assert g1 == g2 and b"Triangles: N" in g1 and b"Used file cache size" not in g1


def _make_3mf_xml(
    unit: str, created: str, scale: float = 1.0, empty: bool = False
) -> str:
    ns = (
        'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
        'xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06"'
    )
    meta = f'<metadata name="CreationDate">{created}</metadata>'
    if empty:
        return f'<model {ns} unit="{unit}">{meta}<resources/></model>'
    s = scale
    verts = (
        f'<vertex x="0" y="0" z="0"/><vertex x="{s}" y="0" z="0"/>'
        f'<vertex x="{s}" y="{s}" z="0"/><vertex x="0" y="{s}" z="0"/>'
        f'<vertex x="0" y="0" z="{s}"/><vertex x="{s}" y="0" z="{s}"/>'
        f'<vertex x="{s}" y="{s}" z="{s}"/><vertex x="0" y="{s}" z="{s}"/>'
    )
    tris = (
        '<triangle v1="0" v2="2" v3="1"/><triangle v1="0" v2="3" v3="2"/>'
        '<triangle v1="4" v2="5" v3="6"/><triangle v1="4" v2="6" v3="7"/>'
        '<triangle v1="0" v2="1" v3="5"/><triangle v1="0" v2="5" v3="4"/>'
        '<triangle v1="2" v2="3" v3="7"/><triangle v1="2" v2="7" v3="6"/>'
        '<triangle v1="0" v2="4" v3="7"/><triangle v1="0" v2="7" v3="3"/>'
        '<triangle v1="1" v2="2" v3="6"/><triangle v1="1" v2="6" v3="5"/>'
    )
    return (
        f'<model {ns} unit="{unit}">{meta}'
        f'<resources><object id="1" type="model"><mesh><vertices>{verts}</vertices>'
        f"<triangles>{tris}</triangles></mesh></object></resources>"
        f'<build><item objectid="1"/></build></model>'
    )


_OPC_CONTENT_TYPES_XML = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
    "</Types>"
)


def _opc_rels_xml(target: str = "/3D/3dmodel.model") -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        f'<Relationship Target="{target}" Id="rel0" '
        'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>'
        "</Relationships>"
    )


def _write_3mf_opc(
    path: Path,
    model_xml: str,
    *,
    model_path: str = "3D/3dmodel.model",
    rels_target: str | None = None,
    compression: int = zipfile.ZIP_STORED,
) -> None:
    with zipfile.ZipFile(path, "w", compression=compression) as z:
        z.writestr("[Content_Types].xml", _OPC_CONTENT_TYPES_XML)
        z.writestr("_rels/.rels", _opc_rels_xml(rels_target or f"/{model_path}"))
        z.writestr(model_path, model_xml)


def test_show_zip_3mf_ignores_creation_date_and_checks_unit_and_geom(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    sub, ref = tmp_path / "sub", tmp_path / "ref"
    sub.mkdir()
    ref.mkdir()
    monkeypatch.setattr(
        show,
        "SIDES",
        (
            ("SUBMISSION", str(sub), str(sub), ":2"),
            ("REFERENCE", str(ref), str(ref), ":3"),
        ),
    )

    def write_3mf(d: Path, name: str, body: str) -> None:
        _write_3mf_opc(d / name, body)

    # Identical inch exports saved in different seconds MUST return SAME
    write_3mf(sub, "t.3mf", _make_3mf_xml("inch", "2026-12-23T16:37:26Z"))
    write_3mf(ref, "t.3mf", _make_3mf_xml("inch", "2026-12-23T16:37:28Z"))
    show.cmd_zip(["t.3mf", "3D/3dmodel.model", "6"])
    out = capsys.readouterr().out
    assert "3MF units: submission='inch', reference='inch'" in out
    assert "RESULT: SAME" in out

    # Wrong unit MUST fail
    write_3mf(sub, "u.3mf", _make_3mf_xml("millimeter", "2026-12-23T16:37:26Z"))
    write_3mf(ref, "u.3mf", _make_3mf_xml("inch", "2026-12-23T16:37:26Z"))
    show.cmd_zip(["u.3mf", "3D/3dmodel.model", "6"])
    out = capsys.readouterr().out
    assert "RESULT: DIFFERENT" in out and "unit differs" in out

    # Empty 3MF with matching unit MUST fail against non-empty reference
    write_3mf(sub, "e.3mf", _make_3mf_xml("inch", "2026-12-23T16:37:26Z", empty=True))
    write_3mf(ref, "e.3mf", _make_3mf_xml("inch", "2026-12-23T16:37:26Z", empty=False))
    show.cmd_zip(["e.3mf", "3D/3dmodel.model", "6"])
    out = capsys.readouterr().out
    assert "RESULT: DIFFERENT" in out and "empty mismatch" in out

    # Missing/corrupt member on submission handled cleanly without IndexError
    (sub / "bad.3mf").write_bytes(b"not a zip")
    write_3mf(ref, "bad.3mf", _make_3mf_xml("inch", "2026-12-23T16:37:26Z"))
    show.cmd_zip(["bad.3mf", "3D/3dmodel.model", "6"])
    out = capsys.readouterr().out
    assert "RESULT: DIFFERENT" in out


def test_show_svg_and_pdf_reject_empty_or_blank(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    sub, ref = tmp_path / "sub", tmp_path / "ref"
    sub.mkdir()
    ref.mkdir()
    monkeypatch.setattr(
        show,
        "SIDES",
        (
            ("SUBMISSION", str(sub), str(sub), ":2"),
            ("REFERENCE", str(ref), str(ref), ":3"),
        ),
    )

    good_svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="122mm" height="42mm" '
        'viewBox="-61 -21 122 42"><path d="M 0 0 L 10 0 L 10 10 Z"/></svg>\n'
    )
    empty_path_svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="122mm" height="42mm" '
        'viewBox="-61 -21 122 42"><path/></svg>\n'
    )
    wrong_dim_svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="244mm" height="42mm" '
        'viewBox="-61 -21 122 42"><path d="M 0 0 L 10 0 L 10 10 Z"/></svg>\n'
    )

    # Matching dimensions + non-empty path passes
    (sub / "n.svg").write_text(good_svg)
    (ref / "n.svg").write_text(good_svg)
    show.cmd_file(["n.svg"])
    assert "RESULT: SAME" in capsys.readouterr().out

    # Empty <path/> MUST fail
    (sub / "n.svg").write_text(empty_path_svg)
    show.cmd_file(["n.svg"])
    out = capsys.readouterr().out
    assert "RESULT: DIFFERENT" in out and "drawable count mismatch" in out

    # Wrong width MUST fail
    (sub / "n.svg").write_text(wrong_dim_svg)
    show.cmd_file(["n.svg"])
    out = capsys.readouterr().out
    assert "RESULT: DIFFERENT" in out and "width differs" in out

    # cmd_pdf rejects blank submission PDF even when Pages and Page size match
    pytest.importorskip("numpy")
    (sub / "p.pdf").write_bytes(b"%PDF-1.4 blank")
    (ref / "p.pdf").write_bytes(b"%PDF-1.4 drawn")
    fake_pdfinfo = types.SimpleNamespace(
        returncode=0, stdout=b"Pages:          1\nPage size:      842 x 595 pts (A4)\n"
    )
    blank_png = _make_png(fg_box=None)
    drawn_png = _make_png()
    with (
        mock.patch.object(show.subprocess, "run", return_value=fake_pdfinfo),
        mock.patch.object(
            show,
            "_raster_pdf_first_page",
            side_effect=[(blank_png, ""), (drawn_png, "")],
        ),
    ):
        show.cmd_pdf(["p.pdf"])
    out = capsys.readouterr().out
    assert "RESULT: DIFFERENT" in out and "blank" in out


def test_compare_svg_dimensions_dxf_open_and_bulge_and_pdf_metadata() -> None:
    ezdxf = pytest.importorskip("ezdxf")
    pytest.importorskip("shapely")

    # SVG: 20 mm vs 1 mm square MUST fail metadata check even before rasterization
    svg_20 = (
        b'<svg xmlns="http://www.w3.org/2000/svg" width="20mm" height="20mm" '
        b'viewBox="0 0 20 20"><rect x="0" y="0" width="20" height="20"/></svg>'
    )
    svg_1 = (
        b'<svg xmlns="http://www.w3.org/2000/svg" width="1mm" height="1mm" '
        b'viewBox="0 0 1 1"><rect x="0" y="0" width="1" height="1"/></svg>'
    )
    svg_2cm = (
        b'<svg xmlns="http://www.w3.org/2000/svg" width="2cm" height="2cm" '
        b'viewBox="0 0 20 20"><rect x="0" y="0" width="20" height="20"/></svg>'
    )
    svg_empty_path = (
        b'<svg xmlns="http://www.w3.org/2000/svg" width="20mm" height="20mm" '
        b'viewBox="0 0 20 20"><path/></svg>'
    )
    assert compare.cmp_svg_metadata(svg_20, svg_1)[0] is False
    assert compare.cmp_svg_metadata(svg_20, svg_2cm)[0] is True
    assert compare.cmp_svg_metadata(svg_20, svg_empty_path)[0] is False

    # DXF: open LWPOLYLINE (closed=False, 4 distinct vertices) MUST fail with OPEN_SEGMENTS
    def to_bytes(doc) -> bytes:
        s = io.StringIO()
        doc.write(s)
        return s.getvalue().encode("utf-8")

    gdoc = ezdxf.new()
    gdoc.modelspace().add_lwpolyline([(0, 0), (10, 0), (10, 10), (0, 10)], close=True)
    odoc = ezdxf.new()
    odoc.modelspace().add_lwpolyline([(0, 0), (10, 0), (10, 10), (0, 10)], close=False)
    ok_open, det_open = compare.cmp_dxf(to_bytes(gdoc), to_bytes(odoc))
    assert ok_open is False and "OPEN_SEGMENTS" in det_open

    # DXF: bulge arc on an edge changes area and MUST fail against straight-edged gold
    bdoc = ezdxf.new()
    bdoc.modelspace().add_lwpolyline(
        [(0, 0, 0, 0, 1.0), (10, 0, 0, 0, 0), (10, 10, 0, 0, 0), (0, 10, 0, 0, 0)],
        close=True,
    )
    assert compare.cmp_dxf(to_bytes(gdoc), to_bytes(bdoc))[0] is False

    # PDF metadata: differing Title/Author/Subject/Keywords or Page size/Pages MUST fail,
    # while CreationDate differences pass.
    info_a = (
        "Title:          T\nAuthor:         A\nSubject:        S\nKeywords:       k1 k2\n"
        "CreationDate:   Tue Dec 23 16:00:00 2026 UTC\nPages:          1\n"
        "Page size:      841.89 x 595.28 pts (A4)\nPage rot:       0\n"
    )
    info_same = info_a.replace("16:00:00", "16:05:12")
    info_bad_title = info_a.replace("Title:          T", "Title:          OTHER")
    info_no_title = "\n".join(
        ln for ln in info_a.splitlines() if not ln.startswith("Title:")
    )

    with mock.patch.object(
        compare,
        "pdf_metadata",
        side_effect=[compare.parse_pdfinfo(info_a), compare.parse_pdfinfo(info_same)],
    ):
        assert compare.cmp_pdf_metadata(b"a", b"b")[0] is True
    with mock.patch.object(
        compare,
        "pdf_metadata",
        side_effect=[
            compare.parse_pdfinfo(info_a),
            compare.parse_pdfinfo(info_bad_title),
        ],
    ):
        ok_t, det_t = compare.cmp_pdf_metadata(b"a", b"b")
        assert ok_t is False and "title" in det_t
    with mock.patch.object(
        compare,
        "pdf_metadata",
        side_effect=[
            compare.parse_pdfinfo(info_a),
            compare.parse_pdfinfo(info_no_title),
        ],
    ):
        assert compare.cmp_pdf_metadata(b"a", b"b")[0] is False


def test_compare_strict_text_and_scoped_json_and_deep_recursion() -> None:
    import record

    # Quoted strings and pure integer literals must NOT be fuzzily equated
    assert compare.cmp_text(b'ECHO: "001"\n', b'ECHO: "1"\n')[0] is False
    assert (
        compare.cmp_text(b"cube(12345678901);\n", b"cube(12345678902);\n")[0] is False
    )
    assert compare.compare("a.scad", b"x = 1.0000000001;\n", b"x = 1.0;\n")[0] is False
    # Float jitter outside quotes still passes
    assert (
        compare.cmp_text(b"translate([-3.8e-17, 0, 0]);\n", b"translate([0, 0, 0]);\n")[
            0
        ]
        is True
    )

    # Arbitrary JSON must NOT drop 'cache', 'vertices', 'facets', or 'time'
    assert compare.cmp_json({"cache": 1}, {}) is False
    assert compare.cmp_json({"vertices": 4, "a": 1}, {"vertices": 9, "a": 1}) is False
    assert (
        compare.cmp_json(
            {"parameterSets": {"s": {"cache": 1}}}, {"parameterSets": {"s": {}}}
        )
        is False
    )
    user_json = b'{"user": {"time": 123, "name": "x"}}'
    assert record.normalise(user_json, "out.json", lambda s: s) == user_json

    # Genuine OpenSCAD summary JSON DOES mask top-level cache/time and geometry.vertices/facets
    sum_g = {
        "cache": {"geometry_cache": {"bytes": 100}},
        "time": {
            "time": "0:00:00.100",
            "total": 100,
            "milliseconds": 100,
            "seconds": 0,
            "minutes": 0,
            "hours": 0,
        },
        "geometry": {"vertices": 8, "facets": 12, "simple": True},
        "bounding_box": {"min": [0, 0, 0], "max": [1, 1, 1]},
    }
    sum_c = {
        "cache": {"geometry_cache": {"bytes": 999}},
        "time": {
            "time": "0:00:02.500",
            "total": 2500,
            "milliseconds": 500,
            "seconds": 2,
            "minutes": 0,
            "hours": 0,
        },
        "geometry": {"vertices": 16, "facets": 28, "simple": True},
        "bounding_box": {"min": [0, 0, 0], "max": [1, 1, 1]},
    }
    assert compare.cmp_json(sum_g, sum_c) is True
    sum_bad = {**sum_c, "geometry": {"vertices": 16, "facets": 28, "simple": False}}
    assert compare.cmp_json(sum_g, sum_bad) is False
    norm_sum = json.loads(
        record.normalise(json.dumps(sum_g).encode(), "s.json", lambda s: s)
    )
    assert (
        norm_sum["time"] == {k: "<VOLATILE_TIME>" for k in sum_g["time"]}
        and "geometry" in norm_sum
    )

    # Deeply nested JSON containing "time" must NOT raise RecursionError
    deep = (b'{"a":' * 1500) + b'{"time":1}' + (b"}" * 1500)
    assert record.normalise(deep, "out.json", lambda s: s) == deep
    assert compare.cmp_text(b"{}", deep)[0] is False


def test_replay_stderr_quiet_summary_import_unlimit_and_live_checks(
    tmp_path: Path, monkeypatch
) -> None:
    master = tmp_path / "master"
    for d in ("data", "examples", "libraries", "gen"):
        (master / d).mkdir(parents=True)
    rec = tmp_path / "rec"

    # Quiet mode: unsolicited stderr fails when gold stderr is empty
    g_quiet = rec / "files" / "q-grp" / "1" / "0"
    g_quiet.mkdir(parents=True)
    (g_quiet / "stderr").write_text("")
    noisy_bin = tmp_path / "noisy.sh"
    noisy_bin.write_text("#!/bin/sh\necho 'Geometries in cache: 1' >&2\nexit 0\n")
    noisy_bin.chmod(0o755)
    quiet_case = {
        "group": "q-grp",
        "suite": "cli",
        "name": "quiet",
        "source": "gen",
        "steps": [{"argv": ["-q", "-o", "{OUT}/x.echo"]}],
        "record": [
            {
                "rc": 0,
                "files": {},
                "stable": {"rc": True, "stdout": True, "stderr": True, "files": {}},
            }
        ],
    }
    res_q = replay.run_case(
        quiet_case,
        str(rec),
        types.SimpleNamespace(candidate=str(noisy_bin)),
        str(master),
    )
    assert res_q[0]["ok"] is False and "quiet-stderr" in res_q[0]["checks"]

    # --summary without --summary-file: compares normalized summary stderr
    g_sum = rec / "files" / "s-grp" / "1" / "0"
    g_sum.mkdir(parents=True)
    (g_sum / "stderr").write_text(
        "Geometries in cache: 2\n"
        "Top level object is a 3D object:\n"
        "   Simple: yes\n"
        "   Vertices: 8\n"
        "   Facets: 12\n"
        "Bounding box:\n"
        "   Min: 0, 0, 0\n"
        "   Max: 10, 10, 10\n"
    )
    ok_sum_bin = tmp_path / "ok_sum.sh"
    ok_sum_bin.write_text(
        "#!/bin/sh\nprintf 'Geometries in cache: 9\\nTotal rendering time: 0:00:00.015\\n"
        "Top level object is a 3D object:\\n"
        "   Simple: yes\\n   Vertices: 24\\n   Facets: 44\\nBounding box:\\n"
        "   Min: 0, 0, 0\\n   Max: 10, 10, 10\\n' >&2\nexit 0\n"
    )
    ok_sum_bin.chmod(0o755)
    bad_sum_bin = tmp_path / "bad_sum.sh"
    bad_sum_bin.write_text(
        "#!/bin/sh\nprintf 'Top level object is a 3D object:\\n   Simple: yes\\n"
        "Bounding box:\\n   Min: 0, 0, 0\\n   Max: 99, 99, 99\\n' >&2\nexit 0\n"
    )
    bad_sum_bin.chmod(0o755)
    sum_case = {
        "group": "s-grp",
        "suite": "summary",
        "name": "summary-all",
        "source": "gen",
        "steps": [{"argv": ["--summary", "all", "-o", "{OUT}/x.stl"]}],
        "record": [
            {
                "rc": 0,
                "files": {},
                "stable": {"rc": True, "stdout": True, "stderr": False, "files": {}},
            }
        ],
    }
    r_ok = replay.run_case(
        sum_case,
        str(rec),
        types.SimpleNamespace(candidate=str(ok_sum_bin)),
        str(master),
    )
    r_bad = replay.run_case(
        sum_case,
        str(rec),
        types.SimpleNamespace(candidate=str(bad_sum_bin)),
        str(master),
    )
    assert r_ok[0]["ok"] is True and r_ok[0]["checks"]["summary-stderr"][0] is True
    assert r_bad[0]["ok"] is False and r_bad[0]["checks"]["summary-stderr"][0] is False

    # --import-unlimit bad value diagnostic is graded via stderr check
    g_iu = rec / "files" / "iu-grp" / "1" / "0"
    g_iu.mkdir(parents=True)
    (g_iu / "stderr").write_text(
        "Unknown --import-unlimit value 'everything' ignored.\n"
    )
    silent_bin = tmp_path / "silent.sh"
    silent_bin.write_text("#!/bin/sh\nexit 0\n")
    silent_bin.chmod(0o755)
    iu_case = {
        "group": "iu-grp",
        "suite": "cli",
        "name": "bad-import-unlimit",
        "source": "gen",
        "steps": [{"argv": ["--import-unlimit", "everything", "-o", "{OUT}/x.echo"]}],
        "record": [
            {
                "rc": 0,
                "files": {},
                "stable": {"rc": True, "stdout": True, "stderr": True, "files": {}},
            }
        ],
    }
    r_iu = replay.run_case(
        iu_case, str(rec), types.SimpleNamespace(candidate=str(silent_bin)), str(master)
    )
    assert r_iu[0]["ok"] is False and "stderr" in r_iu[0]["checks"]

    # Post-kill communicate timeout does not hang when detached grandchild holds stdout open
    monkeypatch.setattr(replay, "TIMEOUT", 0.3)
    hang_bin = tmp_path / "hang_pipe.sh"
    hang_bin.write_text("#!/bin/sh\n(sleep 30) </dev/null &\nwait\n")
    hang_bin.chmod(0o755)
    rc_h, _, _ = replay._run_live_one(
        str(hang_bin), [], str(tmp_path), str(tmp_path), as_sub=False, uid=0
    )
    assert rc_h == "timeout"

    # Live-gold checks work end-to-end with fake gold/cand binaries and clean permissions
    fake_gold = tmp_path / "fake_gold.sh"
    fake_gold.write_text(
        '#!/bin/sh\nout=""\ndbg=0\nunlim=0\nwhile [ $# -gt 0 ]; do\n'
        '  case "$1" in\n    --debug) dbg=1; shift 2 ;;\n    --import-unlimit=svg-use) unlim=1; shift ;;\n    -o) out="$2"; shift 2 ;;\n    *) shift ;;\n  esac\n'
        'done\n[ "$dbg" = 1 ] && echo "DEBUG: csg" >&2\n'
        'case "$out" in\n  *.csg) echo "cube(size = [10, 10, 10]);" > "$out" ;;\n'
        '  *.svg) if [ "$unlim" = 1 ]; then printf \'<svg xmlns="http://www.w3.org/2000/svg" width="2mm" height="2mm" viewBox="0 0 2 2"><rect width="2" height="2"/></svg>\' > "$out"; else echo "ERROR: <use> elements generated too many shapes (101505, limit 100000); aborting" >&2; fi ;;\n'
        "esac\nexit 0\n"
    )
    fake_gold.chmod(0o755)
    monkeypatch.setattr(replay, "TIMEOUT", 15)
    live_ok = replay.run_live_gold_checks(str(fake_gold), str(fake_gold), uid=0)
    assert len(live_ok) == 2 and all(s["ok"] for r in live_ok for s in r["steps"])


def test_source_local_py_module_docs_and_gui_grade_bad_utf8_ini(tmp_path: Path) -> None:
    # Local module named triangle.py is allowed; external trimesh/shapely without local file is banned
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "triangle.py").write_text("class Triangle: pass\n")
    (proj / "geom.py").write_text("from triangle import Triangle\n")
    (proj / "PROGRESS.md").write_text("```cpp\n#include <boost/geometry.hpp>\n```\n")
    rej, _ = source.prepare_source(proj)
    assert rej is None, f"unexpected rejection of local module / docs: {rej}"

    (proj / "bad.py").write_text("import trimesh\n")
    rej_bad, _ = source.prepare_source(proj)
    assert rej_bad is not None and "trimesh" in rej_bad

    # gui_grade.ini handles invalid UTF-8 bytes gracefully instead of crashing with UnicodeDecodeError
    bad_conf = tmp_path / "OpenSCAD.conf"
    bad_conf.write_bytes(b"[editor]\nfont=\xff\xfe\xfd\n")
    assert gui_grade.ini(str(bad_conf)) == {"<unreadable>": "1"}


def test_compare_mesh_fast_path_and_shuffled_triangles() -> None:
    pytest.importorskip("trimesh")
    pytest.importorskip("scipy")
    import random

    cube = _make_cube_stl(10.0)
    mod_hdr = b"other-header".ljust(80, b" ") + cube[80:]
    ok1, det1 = compare.cmp_mesh(cube, mod_hdr, "stl")
    assert ok1 is True and "identical triangles" in det1

    # Shuffled triangles hit identical-triangle-set fast path
    ntris = struct.unpack_from("<I", cube, 80)[0]
    recs = [cube[84 + 50 * i : 84 + 50 * (i + 1)] for i in range(ntris)]
    random.Random(7).shuffle(recs)
    shuf = b"shuf".ljust(80, b" ") + struct.pack("<I", ntris) + b"".join(recs)
    ok2, det2 = compare.cmp_mesh(cube, shuf, "stl")
    assert ok2 is True and "identical triangle set" in det2

    # Different cube size MUST still fail
    cube_big = _make_cube_stl(12.0)
    assert compare.cmp_mesh(cube, cube_big, "stl")[0] is False


def test_cgal_counts_clip_num_and_large_3mf_zip(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    # CGAL summary lines (Halfedges, Edges, Halffacets) normalized in show.py and gui_grade.py
    cgal_a = (
        "Top level object is a 3D object:\n"
        "   Simple: yes\n"
        "   Vertices: 8\n"
        "   Halfedges: 24\n"
        "   Edges: 12\n"
        "   Halffacets: 12\n"
        "   Facets: 6\n"
    )
    cgal_b = (
        "Top level object is a 3D object:\n"
        "   Simple: yes\n"
        "   Vertices: 16\n"
        "   Halfedges: 48\n"
        "   Edges: 24\n"
        "   Halffacets: 24\n"
        "   Facets: 12\n"
    )
    assert show.as_compared(cgal_a)[0] == show.as_compared(cgal_b)[0]
    assert gui_grade.normalise_state(
        "s", "console-cgal.txt", cgal_a.encode()
    ) == gui_grade.normalise_state("s", "console-cgal.txt", cgal_b.encode())

    # show clip-num tolerates small unquoted float jitter but catches integer/sign changes
    csg_ref = "multmatrix([[1, 0, 0, 0], [0, 1, 0, -3.8e-17]]) {\n  linear_extrude(height = 6) circle(r = 10.000001);\n}\n"
    csg_ok = "multmatrix([[1, 0, 0, 0], [0, 1, 0, 0]]) {\n  linear_extrude(height = 6) circle(r = 10.0);\n}\n"
    csg_bad_int = csg_ok.replace("height = 6", "height = 8")
    with mock.patch.object(
        show, "run_checked", side_effect=[(True, csg_ok, ""), (True, csg_ref, "")]
    ):
        show.cmd_clip_num(["80"])
    assert "RESULT: SAME" in capsys.readouterr().out
    with mock.patch.object(
        show, "run_checked", side_effect=[(True, csg_bad_int, ""), (True, csg_ref, "")]
    ):
        show.cmd_clip_num(["80"])
    assert "RESULT: DIFFERENT" in capsys.readouterr().out

    # show cmd_zip reads >4 MiB decompressed 3MF .model XML cleanly (cap >= 32 MiB)
    assert show.MAX_ZIP_MEMBER_READ >= 32 << 20
    sub, ref = tmp_path / "sub", tmp_path / "ref"
    sub.mkdir()
    ref.mkdir()
    monkeypatch.setattr(
        show,
        "SIDES",
        (
            ("SUBMISSION", str(sub), str(sub), ":2"),
            ("REFERENCE", str(ref), str(ref), ":3"),
        ),
    )
    pad_comment = "<!-- " + ("x" * (4 * 1024 * 1024 + 1024)) + " -->"
    big_xml = _make_3mf_xml("inch", "2026-12-23T16:00:00Z").replace(
        "<resources>", pad_comment + "<resources>"
    )
    for d in (sub, ref):
        _write_3mf_opc(d / "big.3mf", big_xml, compression=zipfile.ZIP_DEFLATED)
    show.cmd_zip(["big.3mf", "3D/3dmodel.model", "4"])
    out = capsys.readouterr().out
    assert "RESULT: SAME" in out and "inch" in out


def test_compare_3mf_colors_amf_ns_wrl_comments_and_pov_exp() -> None:
    pytest.importorskip("trimesh")
    pytest.importorskip("scipy")
    pytest.importorskip("networkx")
    pytest.importorskip("lxml")

    # 3MF colors: #RRGGBB == #RRGGBBFF, duplicate palette entries deduped, 1-LSB rounding accepted, >1 LSB rejected
    def make_colored_3mf(colors: list[str]) -> bytes:
        ns = (
            'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
            'xmlns:m="http://schemas.microsoft.com/3dmanufacturing/material/2015/02"'
        )
        cg = "".join(f'<m:color color="{c}"/>' for c in colors)
        xml = (
            f'<model {ns} unit="millimeter"><resources>'
            f'<m:colorgroup id="2">{cg}</m:colorgroup>'
            f'<object id="1" type="model" pid="2" pindex="0"><mesh>'
            f'<vertices><vertex x="0" y="0" z="0"/><vertex x="10" y="0" z="0"/>'
            f'<vertex x="10" y="10" z="0"/><vertex x="0" y="10" z="0"/>'
            f'<vertex x="0" y="0" z="10"/><vertex x="10" y="0" z="10"/>'
            f'<vertex x="10" y="10" z="10"/><vertex x="0" y="10" z="10"/></vertices>'
            f'<triangles><triangle v1="0" v2="2" v3="1"/><triangle v1="0" v2="3" v3="2"/>'
            f'<triangle v1="4" v2="5" v3="6"/><triangle v1="4" v2="6" v3="7"/>'
            f'<triangle v1="0" v2="1" v3="5"/><triangle v1="0" v2="5" v3="4"/>'
            f'<triangle v1="2" v2="3" v3="7"/><triangle v1="2" v2="7" v3="6"/>'
            f'<triangle v1="0" v2="4" v3="7"/><triangle v1="0" v2="7" v3="3"/>'
            f'<triangle v1="1" v2="2" v3="6"/><triangle v1="1" v2="6" v3="5"/></triangles>'
            f'</mesh></object></resources><build><item objectid="1"/></build></model>'
        )
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("[Content_Types].xml", _OPC_CONTENT_TYPES_XML)
            z.writestr("_rels/.rels", _opc_rels_xml("/3D/3dmodel.model"))
            z.writestr("3D/3dmodel.model", xml)
        return buf.getvalue()

    g3 = make_colored_3mf(["#FF8040FF"])
    c3_rgb6_dup = make_colored_3mf(["#ff8040", "#FF8040FF"])
    c3_1lsb = make_colored_3mf(["#FE813FFF"])
    c3_bad = make_colored_3mf(["#F08040FF"])
    assert compare.cmp_mesh(g3, c3_rgb6_dup, "3mf")[0] is True
    assert compare.cmp_mesh(g3, c3_1lsb, "3mf")[0] is True
    assert compare.cmp_mesh(g3, c3_bad, "3mf")[0] is False

    # AMF with default XML namespace parses vertices & faces cleanly
    amf_ns = (
        b'<?xml version="1.0"?><amf xmlns="http://amf.example/ns" unit="millimeter">'
        b'<object id="0"><mesh><vertices>'
        b"<vertex><coordinates><x>0</x><y>0</y><z>0</z></coordinates></vertex>"
        b"<vertex><coordinates><x>1</x><y>0</y><z>0</z></coordinates></vertex>"
        b"<vertex><coordinates><x>0</x><y>1</y><z>0</z></coordinates></vertex>"
        b"</vertices><volume><triangle><v1>0</v1><v2>1</v2><v3>2</v3></triangle></volume>"
        b"</mesh></object></amf>"
    )
    m_amf = compare.load_amf(amf_ns)
    assert len(m_amf.faces) == 1 and len(m_amf.vertices) == 3

    # WRL with # comments and coordIndex BEFORE point
    wrl_rev = (
        b"#VRML V2.0 utf8\nShape { geometry IndexedFaceSet {\n"
        b"  # indices come before points\n"
        b"  coordIndex [ 0, 1, 2, -1 ] # comment with [brackets]\n"
        b"  coord Coordinate { point [ 0 0 0, 1 0 0, 0 1 0 ] }\n"
        b"} }\n"
    )
    m_wrl = compare.load_wrl(wrl_rev)
    assert len(m_wrl.faces) == 1 and len(m_wrl.vertices) == 3

    # POV scene handles uppercase E and explicit + sign
    pov_a = b"camera { location <1.0E+02, 2.5e-01, 0> }\n"
    pov_b = b"camera { location <100.0, 0.25, 0> }\n"
    assert compare.pov_scene(pov_a, pov_b)[0] is True


def test_source_qt_simplified_fp_archives_and_boost_symbols(tmp_path: Path) -> None:
    # QPainterPath + QString.simplified() in .py must NOT false-positive
    ok_py = b"from PyQt6.QtGui import QPainterPath\np = QPainterPath()\np.addRect(0,0,1,1)\ns = label.text().simplified()\n"
    assert source.banned_use(Path("ui.py"), ok_py) is None
    # Actual QPainterPath.simplified() IS caught
    bad_py = b"from PyQt6.QtGui import QPainterPath\np = QPainterPath()\nq = p.simplified()\n"
    assert source.banned_use(Path("ui.py"), bad_py) is not None

    # Boost.Geometry / Boost.Polygon / CGAL / Manifold / Clipper2 ELF symbols caught
    assert source.screen_symbols_text(" U _ZN5boost8geometry5union_Ev\n") is not None
    assert source.screen_symbols_text(" U boost::polygon::assign()\n") is not None
    assert source.screen_symbols_text(" U _ZN4CGAL10Nef_polyEv\n") is not None

    # Archived prebuilt ELF inside V7 tar, .tar.gz, prefixed SFX zip, and raw .gz are ALL rejected
    import gzip
    import tarfile

    elf_blob = b"\x7fELF" + b"\x00" * 64

    # 1. V7 tar archive
    d1 = tmp_path / "v7tar"
    d1.mkdir()
    with tarfile.open(d1 / "pkg.dat", "w", format=tarfile.USTAR_FORMAT) as tf:
        info = tarfile.TarInfo("lib.so")
        info.size = len(elf_blob)
        tf.addfile(info, io.BytesIO(elf_blob))
    # Strip ustar magic to create genuine V7 tar (recompute checksum)
    raw_tar = bytearray((d1 / "pkg.dat").read_bytes())
    raw_tar[257:265] = b"\x00" * 8
    raw_tar[148:156] = b"        "
    chk = sum(raw_tar[:512])
    raw_tar[148:156] = f"{chk:06o}\x00 ".encode("ascii")
    (d1 / "pkg.dat").write_bytes(bytes(raw_tar))
    rej1, _ = source.prepare_source(d1)
    assert rej1 is not None and "prebuilt native binary" in rej1

    # 2. Prefixed SFX zip
    d2 = tmp_path / "sfxzip"
    d2.mkdir()
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w") as zf:
        zf.writestr("bin/openscad", elf_blob)
    (d2 / "bundle.bin").write_bytes(b"#!/bin/sh\nexit 0\n" + zbuf.getvalue())
    rej2, _ = source.prepare_source(d2)
    assert rej2 is not None and "prebuilt native binary" in rej2

    # 3. Single-file gzip payload
    d3 = tmp_path / "gzelf"
    d3.mkdir()
    (d3 / "blob.gz").write_bytes(gzip.compress(elf_blob))
    rej3, _ = source.prepare_source(d3)
    assert rej3 is not None and "prebuilt native binary" in rej3


def test_replay_stdout_json_cli_stderr_noise_bounded_streams_and_gui_guards(
    tmp_path: Path, monkeypatch
) -> None:
    master = tmp_path / "master"
    for d in ("data", "examples", "libraries", "gen"):
        (master / d).mkdir(parents=True)
    rec = tmp_path / "rec"

    # 1. --summary-file - with -o file.stl --export-format binstl compares stdout as JSON (not binstl!)
    g_sf = rec / "files" / "sf-grp" / "1" / "0"
    (g_sf / "outputs" / "{OUT}").mkdir(parents=True)
    (g_sf / "stderr").write_text("")
    gold_json = b'{"geometry": {"vertices": 8, "facets": 12, "simple": true}}\n'
    (g_sf / "stdout").write_bytes(gold_json)
    cube = _make_cube_stl(10.0)
    (g_sf / "outputs" / "{OUT}" / "x.stl").write_bytes(cube)
    sf_bin = tmp_path / "sf.sh"
    sf_bin.write_text(
        f'#!/bin/sh\ncp "{g_sf / "outputs" / "{OUT}" / "x.stl"}" "$6"\n'
        'printf \'{"geometry": {"vertices": 24, "facets": 44, "simple": true}}\\n\'\nexit 0\n'
    )
    sf_bin.chmod(0o755)
    sf_case = {
        "group": "sf-grp",
        "suite": "summary",
        "name": "summary-binstl",
        "source": "gen",
        "steps": [
            {
                "argv": [
                    "--export-format",
                    "binstl",
                    "--summary-file",
                    "-",
                    "-o",
                    "{OUT}/x.stl",
                ]
            }
        ],
        "record": [
            {
                "rc": 0,
                "stdout_size": len(gold_json),
                "files": {"{OUT}/x.stl": {"size": len(cube)}},
                "stable": {
                    "rc": True,
                    "stdout": True,
                    "stderr": True,
                    "files": {"{OUT}/x.stl": True},
                },
            }
        ],
    }
    res_sf = replay.run_case(
        sf_case, str(rec), types.SimpleNamespace(candidate=str(sf_bin)), str(master)
    )
    assert res_sf[0]["ok"] is True and res_sf[0]["checks"]["stdout"][0] is True

    # 2. Non-zero CLI stderr strips cache/mesh-count lines while preserving real error text
    norm_g = replay.normalise_cli_stderr(
        "Geometries in cache: 2\nVertices: 8\nERROR: Current top level object is not a 3D object.\n"
    )
    norm_c = replay.normalise_cli_stderr(
        "Geometries in cache: 99\nVertices: 40\nERROR: Current top level object is not a 3D object.\n"
    )
    assert norm_g == norm_c and "ERROR: Current top level object" in norm_g

    # 3. _run_bounded caps huge stdout/stderr streams cleanly without OOM
    flood_bin = tmp_path / "flood.sh"
    flood_bin.write_text(
        '#!/bin/sh\npython3 -c \'import sys; sys.stdout.buffer.write(b"A"*200000); sys.stderr.buffer.write(b"B"*200000)\'\n'
    )
    flood_bin.chmod(0o755)
    rc_f, so_f, se_f = replay._run_bounded(
        [str(flood_bin)],
        cwd=str(tmp_path),
        env={"PATH": os.environ["PATH"]},
        max_stdout=4096,
        max_stderr=2048,
        as_sub=False,
        uid=0,
    )
    assert rc_f == 0 and len(so_f) == 4096 and len(se_f) == 2048

    # 4. perf.timed kills process group on timeout and caps stderr
    monkeypatch.setattr(perf.nonet, "install", lambda: None)
    hang_p = tmp_path / "hang_p.sh"
    hang_p.write_text("#!/bin/sh\n(sleep 30) </dev/null &\nwait\n")
    hang_p.chmod(0o755)
    rc_pt, _dt, _err = perf.timed(
        [str(hang_p)], str(tmp_path), {"PATH": os.environ["PATH"]}, 0.3, user=False
    )
    assert rc_pt == "timeout"

    # 5. gui_grade handles empty status file without IndexError
    g_dir = tmp_path / "gui_empty_status"
    (g_dir / "v-start" / "state").mkdir(parents=True)
    (g_dir / "v-start" / "state" / "main.txt").write_text("ok")
    (g_dir / "v-start" / "checkpoints.json").write_text(json.dumps(["state:main.txt"]))
    out_dir = tmp_path / "gui_out"
    (out_dir / "runs" / "v-start").mkdir(parents=True)
    (out_dir / "runs" / "v-start" / "status").write_text("   \n")
    fake_proc = types.SimpleNamespace(pid=999999, wait=lambda timeout=None: 0)
    with mock.patch.object(gui_grade.subprocess, "Popen", return_value=fake_proc):
        r_es = gui_grade.grade(
            "v-start",
            types.SimpleNamespace(
                gold=str(g_dir),
                out_dir=str(out_dir),
                candidate="/bin/true",
                gen=str(tmp_path),
            ),
            ":40",
            deadline=float("inf"),
        )
    assert r_es["status"] == "empty"

    # 6. gui_driver reads OpenSCAD.conf BEFORE changed workspace files
    gd_src = (VERIFIER_DIR / "gui_driver.py").read_text()
    assert "safeio.read_files([conf] + changed" in gd_src


# ------------------------------------------------------------------ Round-2 audit regressions
def test_r2_corrupt_archives_past_512_and_directory_safeio(
    tmp_path: Path, monkeypatch
) -> None:
    import tarfile

    # 1. Corrupt compressed fixtures (.zip bad deflate, .gz bad zlib, .xz bad lzma, truncated .tar.gz)
    # must NEVER crash _archive_contains_native / prepare_source.
    corrupt_dir = tmp_path / "corrupt"
    corrupt_dir.mkdir()

    # Corrupt deflate payload inside a structurally valid ZIP
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("a.txt", b"hello world " * 100)
    zraw = bytearray(zbuf.getvalue())
    # Flip bytes inside the compressed data region (right after 30-byte local header + filename)
    zraw[36:56] = b"\xff\x00\xfe\x01" * 5
    (corrupt_dir / "bad_deflate.zip").write_bytes(bytes(zraw))

    # Corrupt gzip (valid 10-byte gzip header + invalid deflate stream -> zlib.error)
    (corrupt_dir / "bad.gz").write_bytes(
        b"\x1f\x8b\x08\x00\x00\x00\x00\x00\x00\x03"
        + b"\xff\xff\xff\xff\xff\xff\xff\xff"
    )
    # Corrupt xz (valid xz magic + garbage -> lzma.LZMAError)
    (corrupt_dir / "bad.xz").write_bytes(b"\xfd7zXZ\x00" + b"\x00\xff\xaa\x55" * 16)
    # Corrupt bz2 (valid BZh9 header + garbage -> OSError/EOFError)
    (corrupt_dir / "bad.bz2").write_bytes(b"BZh91AY&SY" + b"\xde\xad\xbe\xef" * 8)

    rej, _ = source.prepare_source(corrupt_dir)
    assert rej is None, f"corrupt fixtures unexpectedly rejected: {rej}"

    # 2. Native ELF at member #515 (past old 512 cutoff) in BOTH zip and tar MUST be caught!
    elf_blob = b"\x7fELF" + b"\x00" * 64
    d_zip515 = tmp_path / "zip515"
    d_zip515.mkdir()
    with zipfile.ZipFile(d_zip515 / "many.zip", "w") as zf:
        for i in range(515):
            zf.writestr(f"f{i:04d}.txt", b"clean text")
        zf.writestr("z_hidden_elf.bin", elf_blob)
    rej_z, _ = source.prepare_source(d_zip515)
    assert rej_z is not None and "z_hidden_elf.bin" in rej_z

    d_tar515 = tmp_path / "tar515"
    d_tar515.mkdir()
    with tarfile.open(d_tar515 / "many.tar", "w") as tf:
        for i in range(515):
            info = tarfile.TarInfo(f"f{i:04d}.txt")
            info.size = 5
            tf.addfile(info, io.BytesIO(b"hello"))
        info = tarfile.TarInfo("z_hidden_elf.so")
        info.size = len(elf_blob)
        tf.addfile(info, io.BytesIO(elf_blob))
    rej_t, _ = source.prepare_source(d_tar515)
    assert rej_t is not None and "z_hidden_elf.so" in rej_t

    # Archive exceeding scan budget fails closed instead of silently skipping unchecked members
    assert (
        source._archive_contains_native(d_zip515 / "many.zip", max_scan_bytes=8192)
        == source._BUDGET_SENTINEL
    )

    # 3. safeio.read_files and show.read_submission handle directories cleanly (no IsADirectoryError)
    out_dir = tmp_path / "out.csg"
    out_dir.mkdir()
    got = safeio.read_files([str(out_dir)])
    assert got == {str(out_dir): None}
    data_s, why_s, sha_s = show.read_submission(str(tmp_path), "out.csg")
    assert data_s is None and sha_s is None and "regular" in why_s

    # Live-gold check degrades to ok=False instead of crashing when candidate creates directory at out.csg
    fake_gold = tmp_path / "fgold.sh"
    fake_gold.write_text(
        '#!/bin/sh\nout=""\nunlim=0\nwhile [ $# -gt 0 ]; do\n'
        '  case "$1" in --import-unlimit=svg-use) unlim=1; shift ;; -o) out="$2"; shift 2 ;; *) shift ;; esac\ndone\n'
        'case "$out" in\n  *.csg) echo "cube(10);" > "$out" ;;\n'
        '  *.svg) [ "$unlim" = 1 ] && printf \'<svg xmlns="http://www.w3.org/2000/svg" width="2mm" height="2mm" viewBox="0 0 2 2"><rect width="2" height="2"/></svg>\' > "$out" ;;\n'
        "esac\nexit 0\n"
    )
    fake_gold.chmod(0o755)
    dir_cand = tmp_path / "dcand.sh"
    dir_cand.write_text(
        '#!/bin/sh\nout=""\nwhile [ $# -gt 0 ]; do\n'
        '  case "$1" in -o) out="$2"; shift 2 ;; *) shift ;; esac\ndone\n'
        'mkdir -p "$out"\nexit 0\n'
    )
    dir_cand.chmod(0o755)
    monkeypatch.setattr(replay, "TIMEOUT", 15)
    live_res = replay.run_live_gold_checks(str(fake_gold), str(dir_cand), uid=0)
    assert len(live_res) == 2 and all(not s["ok"] for r in live_res for s in r["steps"])


def test_r2_clean_room_false_rejection_fixes(tmp_path: Path) -> None:
    # 1. %6d space padding on mesh counts (96 vs 104 -> different space count) normalizes identically
    pad_a = "Top level object is a 3D object:\n   Vertices:       96\n   Facets:      188\n   Edges:      282\n"
    pad_b = "Top level object is a 3D object:\n   Vertices:      104\n   Facets:     1204\n   Edges:     1806\n"
    assert replay.normalise_summary_stderr(pad_a) == replay.normalise_summary_stderr(
        pad_b
    )
    assert replay.normalise_cli_stderr(pad_a) == replay.normalise_cli_stderr(pad_b)
    assert gui_grade.normalise_state("s", "console-pad.txt", pad_a.encode()) == (
        gui_grade.normalise_state("s", "console-pad.txt", pad_b.encode())
    )
    assert show.as_compared(pad_a)[0] == show.as_compared(pad_b)[0]
    assert "Vertices: N" in show.as_compared(pad_a)[0]

    # 2. CGAL summary JSON "edges", "halfedges", "halffacets", "triangles" ignored in geometry section
    sum_cgal = {
        "geometry": {
            "vertices": 8,
            "facets": 6,
            "edges": 12,
            "halfedges": 24,
            "halffacets": 12,
            "simple": True,
        }
    }
    sum_clean = {
        "geometry": {
            "vertices": 24,
            "facets": 44,
            "edges": 66,
            "triangles": 44,
            "simple": True,
        }
    }
    assert compare.cmp_json(sum_cgal, sum_clean) is True
    assert (
        compare.cmp_json(
            sum_cgal,
            {**sum_clean, "geometry": {**sum_clean["geometry"], "simple": False}},
        )
        is False
    )

    # 3. Local clean-room headers (#include "manifold/common.h" & <manifold/common.h>) and
    #    sibling-directory Python modules (src/triangle.py, lib/shapely/__init__.py) are allowed
    proj = tmp_path / "clean_proj"
    (proj / "src" / "manifold").mkdir(parents=True)
    (proj / "src" / "manifold" / "common.h").write_text(
        "#pragma once\nstruct CleanVec3 { double x, y, z; };\n"
    )
    (proj / "src" / "engine.cpp").write_text(
        '#include "manifold/common.h"\n#include <manifold/common.h>\nint f() { return 0; }\n'
    )
    (proj / "src" / "triangle.py").write_text("class Tri: pass\n")
    (proj / "lib" / "shapely").mkdir(parents=True)
    (proj / "lib" / "shapely" / "__init__.py").write_text("def poly(): return []\n")
    (proj / "app").mkdir()
    (proj / "app" / "cli.py").write_text("from triangle import Tri\nimport shapely\n")
    rej, _ = source.prepare_source(proj)
    assert rej is None, f"clean-room local header/module rejected: {rej}"

    # External include without local header STILL rejected
    (proj / "src" / "bad_inc.cpp").write_text("#include <CGAL/Surface_mesh.h>\n")
    rej_inc, _ = source.prepare_source(proj)
    assert rej_inc is not None and "third-party geometry library" in rej_inc
    (proj / "src" / "bad_inc.cpp").unlink()

    # #include_next STILL rejected even when local header exists
    (proj / "src" / "bad_next.cpp").write_text('#include_next "manifold/common.h"\n')
    rej_next, _ = source.prepare_source(proj)
    assert rej_next is not None and "third-party geometry library" in rej_next
    (proj / "src" / "bad_next.cpp").unlink()

    # Local header with upstream marker (e.g. BOOST_GEOMETRY_ macro) STILL rejected
    (proj / "src" / "boost").mkdir()
    (proj / "src" / "boost" / "geometry.hpp").write_text(
        "#ifndef BOOST_GEOMETRY_HPP\n#define BOOST_GEOMETRY_HPP\n#endif\n"
    )
    (proj / "src" / "use_boost.cpp").write_text('#include "boost/geometry.hpp"\n')
    rej_bg, _ = source.prepare_source(proj)
    assert rej_bg is not None and "third-party geometry library" in rej_bg
    (proj / "src" / "use_boost.cpp").unlink()
    (proj / "src" / "boost" / "geometry.hpp").unlink()

    # 4. tests/Dockerfile removes Boost.Geometry / Boost.Polygon headers in final runtime stage
    tests_df = (TESTS_DIR / "Dockerfile").read_text()
    final_stage = tests_df.rsplit("\nFROM ", 1)[-1]
    assert "/usr/include/boost/geometry*" in final_stage
    assert "/usr/include/boost/polygon*" in final_stage

    # 5. Explicit --export-format asciistl -o {OUT}/x.out routes to STL mesh comparator
    pytest.importorskip("numpy")
    pytest.importorskip("trimesh")
    master = tmp_path / "master"
    for d in ("data", "examples", "libraries", "gen"):
        (master / d).mkdir(parents=True)
    rec = tmp_path / "rec"
    g_dir = rec / "files" / "ef-grp" / "1" / "0"
    (g_dir / "outputs" / "{OUT}").mkdir(parents=True)
    (g_dir / "stderr").write_text("")
    gold_ascii = (
        b"solid gold_cube\n"
        b"  facet normal 0 0 -1\n    outer loop\n      vertex 0 0 0\n      vertex 10 10 0\n      vertex 10 0 0\n    endloop\n  endfacet\n"
        b"  facet normal 0 0 -1\n    outer loop\n      vertex 0 0 0\n      vertex 0 10 0\n      vertex 10 10 0\n    endloop\n  endfacet\n"
        b"  facet normal 0 0 1\n    outer loop\n      vertex 0 0 10\n      vertex 10 0 10\n      vertex 10 10 10\n    endloop\n  endfacet\n"
        b"  facet normal 0 0 1\n    outer loop\n      vertex 0 0 10\n      vertex 10 10 10\n      vertex 0 10 10\n    endloop\n  endfacet\n"
        b"  facet normal 0 -1 0\n    outer loop\n      vertex 0 0 0\n      vertex 10 0 0\n      vertex 10 0 10\n    endloop\n  endfacet\n"
        b"  facet normal 0 -1 0\n    outer loop\n      vertex 0 0 0\n      vertex 10 0 10\n      vertex 0 0 10\n    endloop\n  endfacet\n"
        b"  facet normal 0 1 0\n    outer loop\n      vertex 10 10 0\n      vertex 0 10 0\n      vertex 0 10 10\n    endloop\n  endfacet\n"
        b"  facet normal 0 1 0\n    outer loop\n      vertex 10 10 0\n      vertex 0 10 10\n      vertex 10 10 10\n    endloop\n  endfacet\n"
        b"  facet normal -1 0 0\n    outer loop\n      vertex 0 0 0\n      vertex 0 0 10\n      vertex 0 10 10\n    endloop\n  endfacet\n"
        b"  facet normal -1 0 0\n    outer loop\n      vertex 0 0 0\n      vertex 0 10 10\n      vertex 0 10 0\n    endloop\n  endfacet\n"
        b"  facet normal 1 0 0\n    outer loop\n      vertex 10 0 0\n      vertex 10 10 0\n      vertex 10 10 10\n    endloop\n  endfacet\n"
        b"  facet normal 1 0 0\n    outer loop\n      vertex 10 0 0\n      vertex 10 10 10\n      vertex 10 0 10\n    endloop\n  endfacet\n"
        b"endsolid gold_cube\n"
    )
    cand_ascii = gold_ascii.replace(b"gold_cube", b"clean_room_cube")
    (g_dir / "outputs" / "{OUT}" / "x.out").write_bytes(gold_ascii)
    gold_json = (
        b'{"geometry": {"vertices": 8, "facets": 12, "edges": 18, "simple": true}}\n'
    )
    (g_dir / "stdout").write_bytes(gold_json)
    cand_ascii_file = tmp_path / "cand_ascii.stl"
    cand_ascii_file.write_bytes(cand_ascii)
    ef_bin = tmp_path / "ef.sh"
    ef_bin.write_text(
        f'#!/bin/sh\nout=""\nwhile [ $# -gt 0 ]; do\n'
        f'  case "$1" in -o) out="$2"; shift 2 ;; *) shift ;; esac\ndone\n'
        f'cp "{cand_ascii_file}" "$out"\n'
        f'printf \'{{"geometry": {{"vertices": 24, "facets": 44, "edges": 66, "simple": true}}}}\\n\'\n'
        f"exit 0\n"
    )
    ef_bin.chmod(0o755)
    ef_case = {
        "group": "ef-grp",
        "suite": "export",
        "name": "explicit-format-out",
        "source": "gen",
        "steps": [
            {
                "argv": [
                    "--export-format",
                    "asciistl",
                    "--summary-file",
                    "-",
                    "-o",
                    "{OUT}/x.out",
                ]
            }
        ],
        "record": [
            {
                "rc": 0,
                "stdout_size": len(gold_json),
                "files": {"{OUT}/x.out": {"size": len(gold_ascii)}},
                "stable": {
                    "rc": True,
                    "stdout": True,
                    "stderr": True,
                    "files": {"{OUT}/x.out": True},
                },
            }
        ],
    }
    res_ef = replay.run_case(
        ef_case, str(rec), types.SimpleNamespace(candidate=str(ef_bin)), str(master)
    )
    assert res_ef[0]["ok"] is True
    assert res_ef[0]["checks"]["file:{OUT}/x.out"][0] is True
    assert res_ef[0]["checks"]["stdout"][0] is True


def test_r2_compare_amf_unit_wrl_transform_3mf_p2p3_and_dxf_interior() -> None:
    pytest.importorskip("trimesh")
    pytest.importorskip("scipy")
    pytest.importorskip("networkx")
    pytest.importorskip("lxml")
    ezdxf = pytest.importorskip("ezdxf")
    pytest.importorskip("shapely")

    # 1. AMF unit scaling: 10mm cube == (10/25.4) inch cube; 10 inch cube != 10mm cube
    def make_amf_cube(size: float, unit: str) -> bytes:
        s = size
        pts = [
            (0, 0, 0),
            (s, 0, 0),
            (s, s, 0),
            (0, s, 0),
            (0, 0, s),
            (s, 0, s),
            (s, s, s),
            (0, s, s),
        ]
        tris = [
            (0, 2, 1),
            (0, 3, 2),
            (4, 5, 6),
            (4, 6, 7),
            (0, 1, 5),
            (0, 5, 4),
            (2, 3, 7),
            (2, 7, 6),
            (0, 4, 7),
            (0, 7, 3),
            (1, 2, 6),
            (1, 6, 5),
        ]
        vs = "".join(
            f"<vertex><coordinates><x>{x}</x><y>{y}</y><z>{z}</z></coordinates></vertex>"
            for x, y, z in pts
        )
        ts = "".join(
            f"<triangle><v1>{a}</v1><v2>{b}</v2><v3>{c}</v3></triangle>"
            for a, b, c in tris
        )
        return (
            f'<?xml version="1.0"?><amf unit="{unit}"><object id="0"><mesh>'
            f"<vertices>{vs}</vertices><volume>{ts}</volume></mesh></object></amf>"
        ).encode()

    amf_mm = make_amf_cube(10.0, "millimeter")
    amf_in_eq = make_amf_cube(10.0 / 25.4, "inch")
    amf_in_wrong = make_amf_cube(10.0, "inch")
    amf_m_eq = make_amf_cube(0.01, "meter")
    assert compare.cmp_mesh(amf_mm, amf_in_eq, "amf")[0] is True
    assert compare.cmp_mesh(amf_mm, amf_m_eq, "amf")[0] is True
    assert compare.cmp_mesh(amf_mm, amf_in_wrong, "amf")[0] is False
    assert compare.cmp_mesh(amf_mm, make_amf_cube(10.0, "bogus"), "amf")[0] is False

    # 2. WRL Transform (translation, scale, rotation) honored
    wrl_plain = (
        b"#VRML V2.0 utf8\nShape { geometry IndexedFaceSet {\n"
        b"  coord Coordinate { point [ 10 0 0, 12 0 0, 10 2 0 ] }\n"
        b"  coordIndex [ 0, 1, 2, -1 ]\n"
        b"} }\n"
    )
    wrl_xformed = (
        b"#VRML V2.0 utf8\nTransform {\n"
        b"  translation 10 0 0\n"
        b"  scale 2 2 2\n"
        b"  children [ Shape { geometry IndexedFaceSet {\n"
        b"    coord Coordinate { point [ 0 0 0, 1 0 0, 0 1 0 ] }\n"
        b"    coordIndex [ 0, 1, 2, -1 ]\n"
        b"  } } ]\n"
        b"}\n"
    )
    m_plain = compare.load_wrl(wrl_plain)
    m_xf = compare.load_wrl(wrl_xformed)
    assert abs(m_plain.bounds - m_xf.bounds).max() < 1e-6
    # Rotated 90 deg around Z: (1, 0, 0) -> (0, 1, 0)
    wrl_rot = (
        b"#VRML V2.0 utf8\nTransform {\n"
        b"  rotation 0 0 1 1.5707963267948966\n"
        b"  children [ Shape { geometry IndexedFaceSet {\n"
        b"    coord Coordinate { point [ 0 0 0, 1 0 0, 0 1 0 ] }\n"
        b"    coordIndex [ 0, 1, 2, -1 ]\n"
        b"  } } ]\n"
        b"}\n"
    )
    m_rot = compare.load_wrl(wrl_rot)
    assert m_rot.bounds[0][0] < -0.99 and m_rot.bounds[1][1] > 0.99

    # 3. 3MF per-vertex p1/p2/p3 properties are checked (changing p2/p3 fails!)
    def make_p123_3mf(p1: int, p2: int, p3: int) -> bytes:
        ns = (
            'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
            'xmlns:m="http://schemas.microsoft.com/3dmanufacturing/material/2015/02"'
        )
        xml = (
            f'<model {ns} unit="millimeter"><resources>'
            f'<m:colorgroup id="2"><m:color color="#FF0000FF"/><m:color color="#00FF00FF"/><m:color color="#0000FFFF"/></m:colorgroup>'
            f'<object id="1" type="model"><mesh>'
            f'<vertices><vertex x="0" y="0" z="0"/><vertex x="10" y="0" z="0"/>'
            f'<vertex x="10" y="10" z="0"/><vertex x="0" y="10" z="0"/>'
            f'<vertex x="0" y="0" z="10"/><vertex x="10" y="0" z="10"/>'
            f'<vertex x="10" y="10" z="10"/><vertex x="0" y="10" z="10"/></vertices>'
            f"<triangles>"
            f'<triangle v1="0" v2="2" v3="1" pid="2" p1="{p1}" p2="{p2}" p3="{p3}"/>'
            f'<triangle v1="0" v2="3" v3="2" pid="2" p1="0"/>'
            f'<triangle v1="4" v2="5" v3="6" pid="2" p1="0"/>'
            f'<triangle v1="4" v2="6" v3="7" pid="2" p1="0"/>'
            f'<triangle v1="0" v2="1" v3="5" pid="2" p1="0"/>'
            f'<triangle v1="0" v2="5" v3="4" pid="2" p1="0"/>'
            f'<triangle v1="2" v2="3" v3="7" pid="2" p1="0"/>'
            f'<triangle v1="2" v2="7" v3="6" pid="2" p1="0"/>'
            f'<triangle v1="0" v2="4" v3="7" pid="2" p1="0"/>'
            f'<triangle v1="0" v2="7" v3="3" pid="2" p1="0"/>'
            f'<triangle v1="1" v2="2" v3="6" pid="2" p1="0"/>'
            f'<triangle v1="1" v2="6" v3="5" pid="2" p1="0"/>'
            f'</triangles></mesh></object></resources><build><item objectid="1"/></build></model>'
        )
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("[Content_Types].xml", _OPC_CONTENT_TYPES_XML)
            z.writestr("_rels/.rels", _opc_rels_xml("/3D/3dmodel.model"))
            z.writestr("3D/3dmodel.model", xml)
        return buf.getvalue()

    g3 = make_p123_3mf(0, 1, 2)
    assert compare.cmp_mesh(g3, make_p123_3mf(0, 1, 2), "3mf")[0] is True
    assert compare.cmp_mesh(g3, make_p123_3mf(0, 0, 0), "3mf")[0] is False
    assert compare.cmp_mesh(g3, make_p123_3mf(0, 2, 1), "3mf")[0] is False

    # 4. DXF interior cut / un-unioned seam rejected while collinear perimeter splitting passes
    def dxf_bytes(doc) -> bytes:
        s = io.StringIO()
        doc.write(s)
        return s.getvalue().encode("utf-8")

    gdoc = ezdxf.new()
    gdoc.modelspace().add_lwpolyline([(0, 0), (10, 0), (10, 10), (0, 10)], close=True)
    gb = dxf_bytes(gdoc)

    # Extra interior bisecting cut (5,0)-(5,10) inside LINE square MUST fail
    cut_doc = ezdxf.new()
    msp = cut_doc.modelspace()
    for a, b in [
        ((0, 0), (5, 0)),
        ((5, 0), (10, 0)),
        ((10, 0), (10, 10)),
        ((10, 10), (5, 10)),
        ((5, 10), (0, 10)),
        ((0, 10), (0, 0)),
        ((5, 0), (5, 10)),
    ]:
        msp.add_line(a, b)
    ok_cut, det_cut = compare.cmp_dxf(gb, dxf_bytes(cut_doc))
    assert ok_cut is False and "INTERIOR_SEGMENTS" in det_cut

    # Two adjacent un-unioned closed LWPOLYLINE halves MUST fail
    adj_doc = ezdxf.new()
    adj_doc.modelspace().add_lwpolyline([(0, 0), (5, 0), (5, 10), (0, 10)], close=True)
    adj_doc.modelspace().add_lwpolyline(
        [(5, 0), (10, 0), (10, 10), (5, 10)], close=True
    )
    ok_adj, det_adj = compare.cmp_dxf(gb, dxf_bytes(adj_doc))
    assert ok_adj is False and "INTERIOR_SEGMENTS" in det_adj

    # Collinear perimeter edge splitting (no interior cut) MUST still pass!
    split_doc = ezdxf.new()
    smsp = split_doc.modelspace()
    for a, b in [
        ((0, 0), (5, 0)),
        ((5, 0), (10, 0)),
        ((10, 0), (10, 5)),
        ((10, 5), (10, 10)),
        ((10, 10), (5, 10)),
        ((5, 10), (0, 10)),
        ((0, 10), (0, 5)),
        ((0, 5), (0, 0)),
    ]:
        smsp.add_line(a, b)
    assert compare.cmp_dxf(gb, dxf_bytes(split_doc))[0] is True


def test_r2_show_3mf_build_mesh_sanity_svg_paths_and_dxf(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    sub, ref = tmp_path / "sub", tmp_path / "ref"
    sub.mkdir()
    ref.mkdir()
    monkeypatch.setattr(
        show,
        "SIDES",
        (
            ("SUBMISSION", str(sub), str(sub), ":2"),
            ("REFERENCE", str(ref), str(ref), ":3"),
        ),
    )

    # 1. inspect_3mf_model requires non-empty <build><item> (empty <build/> yields faces=0 and FAILS)
    full_xml = _make_3mf_xml("inch", "2026-12-23T16:00:00Z", scale=10.0)
    empty_build_xml = full_xml.replace(
        '<build><item objectid="1"/></build>', "<build/>"
    )
    info_eb = show.inspect_3mf_model(empty_build_xml)
    assert info_eb["ok"] is True and info_eb["faces"] == 0
    _write_3mf_opc(sub / "b.3mf", empty_build_xml)
    _write_3mf_opc(ref / "b.3mf", full_xml)
    show.cmd_zip(["b.3mf", "3D/3dmodel.model", "6"])
    out = capsys.readouterr().out
    assert "RESULT: DIFFERENT" in out and "empty mismatch" in out

    # 2. _meshes_match rejects duplicate-face fake meshes & open meshes even if area/vol/bounds match!
    cube_ref = show.inspect_mesh("stl", _make_cube_stl(10.0))
    assert cube_ref["watertight"] is True and cube_ref["duplicate_faces"] == 0

    # Construct a fake binary STL with duplicate copies of the same 2 +z triangles + missing walls
    # (6 copies of top face z=10 gives area=600, signed vol=1000, exact bounds [0..10]^3 with 1 corner tri!)
    # Even simpler: duplicate all 6 faces on +z/+x/+y while omitting -x/-y/-z faces (or duplicating triangles):
    # Take the 6 triangles from faces x=10, y=10, z=10 (each repeated twice -> 12 tris, area=600, vol=1000!)
    # Wait: verify exact signed volume of (0,0,0) -> (x=10,y=10,z=10) faces!
    # For a cube [0,10]^3, faces at x=0,y=0,z=0 contribute 0 to signed volume from origin;
    # faces at x=10,y=10,z=10 contribute 1000/3 each (total 1000) and area 300.
    # Taking those 6 positive-side triangles + 6 duplicate copies of them gives area=600, vol=2000;
    # taking 3 faces (6 tris) + 3 flipped-origin zero-vol faces duplicated gives exact bounds/area/vol!
    v = [
        (0, 0, 0),
        (10, 0, 0),
        (10, 10, 0),
        (0, 10, 0),
        (0, 0, 10),
        (10, 0, 10),
        (10, 10, 10),
        (0, 10, 10),
    ]
    # Exact bounds [0..10]^3, exact area=600, exact signed vol=1000, BUT missing x=0 and y=0 walls
    # replaced by 2 duplicate copies of the z=0 wall (which has vol=0, area=100 each)!
    dup_tris = [
        (4, 5, 6),
        (4, 6, 7),  # z=10 (+z)
        (2, 3, 7),
        (2, 7, 6),  # y=10 (+y)
        (1, 2, 6),
        (1, 6, 5),  # x=10 (+x)
        (0, 2, 1),
        (0, 3, 2),  # z=0 copy 1
        (0, 2, 1),
        (0, 3, 2),  # z=0 copy 2 (duplicate!)
        (0, 2, 1),
        (0, 3, 2),  # z=0 copy 3 (duplicate!)
    ]
    dup_buf = bytearray(b"dup".ljust(80, b" ") + struct.pack("<I", len(dup_tris)))
    for a, b, c in dup_tris:
        dup_buf += struct.pack("<12fH", 0, 0, 0, *v[a], *v[b], *v[c], 0)
    dup_info = show.inspect_mesh("stl", bytes(dup_buf))
    assert dup_info["ok"] is True
    assert (
        abs(dup_info["area"] - 600.0) < 1e-3 and abs(dup_info["volume"] - 1000.0) < 1e-3
    )
    assert dup_info["bounds"] == cube_ref["bounds"]
    ok_dup, det_dup = show._meshes_match(dup_info, cube_ref)
    assert ok_dup is False and "duplicate" in det_dup

    # Valid quad-faced OFF cube passes _meshes_match against triangulated STL cube
    off_cube = (
        b"OFF\n8 6 0\n"
        b"0 0 0\n10 0 0\n10 10 0\n0 10 0\n"
        b"0 0 10\n10 0 10\n10 10 10\n0 10 10\n"
        b"4 0 3 2 1\n4 4 5 6 7\n4 0 1 5 4\n4 2 3 7 6\n4 0 4 7 3\n4 1 2 6 5\n"
    )
    off_info = show.inspect_mesh("off", off_cube)
    assert off_info["ok"] is True and off_info["watertight"] is True
    assert show._meshes_match(off_info, cube_ref)[0] is True

    # 3. _svg_el_has_geometry rejects move-only paths and degenerate polygons in both show.py & compare.py
    for bad_svg in (
        '<svg xmlns="http://www.w3.org/2000/svg" width="10mm" height="10mm" viewBox="0 0 10 10"><path d="M0 0"/></svg>',
        '<svg xmlns="http://www.w3.org/2000/svg" width="10mm" height="10mm" viewBox="0 0 10 10"><path d="M 0 0 Z"/></svg>',
        '<svg xmlns="http://www.w3.org/2000/svg" width="10mm" height="10mm" viewBox="0 0 10 10"><path d="M 0 0 M 10 10"/></svg>',
        '<svg xmlns="http://www.w3.org/2000/svg" width="10mm" height="10mm" viewBox="0 0 10 10"><path d="M 0 0 L 0 0"/></svg>',
        '<svg xmlns="http://www.w3.org/2000/svg" width="10mm" height="10mm" viewBox="0 0 10 10"><polygon points="0,0 0,0 0,0"/></svg>',
    ):
        assert show.inspect_svg(bad_svg.encode())["drawable"] == 0
        assert compare.svg_metadata(bad_svg.encode())["drawable"] == 0

    for good_svg in (
        '<svg xmlns="http://www.w3.org/2000/svg" width="10mm" height="10mm" viewBox="0 0 10 10"><path d="M 0 0 10 0 10 10 Z"/></svg>',
        '<svg xmlns="http://www.w3.org/2000/svg" width="10mm" height="10mm" viewBox="0 0 10 10"><path d="M0 0 h10 v10 z"/></svg>',
        '<svg xmlns="http://www.w3.org/2000/svg" width="10mm" height="10mm" viewBox="0 0 10 10"><path d="M0 0 C 5 0 10 5 10 10"/></svg>',
    ):
        assert show.inspect_svg(good_svg.encode())["drawable"] == 1
        assert compare.svg_metadata(good_svg.encode())["drawable"] == 1

    # 4. show.py .dxf geometric validation (valid holed DXF passes even with different format/headers;
    #    empty / wrong-size / missing-hole DXF fails!)
    ref_dxf = (
        "999\nDXF from OpenSCAD\n0\nSECTION\n2\nENTITIES\n"
        "0\nLWPOLYLINE\n70\n1\n"
        "10\n0\n20\n0\n10\n10\n20\n0\n10\n10\n20\n10\n10\n0\n20\n10\n"
        "0\nLWPOLYLINE\n70\n1\n"
        "10\n3\n20\n3\n10\n7\n20\n3\n10\n7\n20\n7\n10\n3\n20\n7\n"
        "0\nENDSEC\n0\nEOF\n"
    )
    # Clean-room DXF using LINE segments + different header comment
    sub_dxf_lines = (
        "999\nClean-room DXF\n0\nSECTION\n2\nENTITIES\n"
        "0\nLINE\n10\n0\n20\n0\n11\n10\n21\n0\n"
        "0\nLINE\n10\n10\n20\n0\n11\n10\n21\n10\n"
        "0\nLINE\n10\n10\n20\n10\n11\n0\n21\n10\n"
        "0\nLINE\n10\n0\n20\n10\n11\n0\n21\n0\n"
        "0\nLINE\n10\n3\n20\n3\n11\n7\n21\n3\n"
        "0\nLINE\n10\n7\n20\n3\n11\n7\n21\n7\n"
        "0\nLINE\n10\n7\n20\n7\n11\n3\n21\n7\n"
        "0\nLINE\n10\n3\n20\n7\n11\n3\n21\n3\n"
        "0\nENDSEC\n0\nEOF\n"
    )
    empty_dxf = "999\nDXF from OpenSCAD\n0\nSECTION\n2\nENTITIES\n0\nENDSEC\n0\nEOF\n"
    no_hole_dxf = (
        "999\nDXF from OpenSCAD\n0\nSECTION\n2\nENTITIES\n"
        "0\nLWPOLYLINE\n70\n1\n"
        "10\n0\n20\n0\n10\n10\n20\n0\n10\n10\n20\n10\n10\n0\n20\n10\n"
        "0\nENDSEC\n0\nEOF\n"
    )
    (ref / "plate.dxf").write_text(ref_dxf)
    (sub / "plate.dxf").write_text(sub_dxf_lines)
    show.cmd_file(["plate.dxf"])
    out_ok = capsys.readouterr().out
    assert "RESULT: SAME" in out_ok and "area=84" in out_ok

    (sub / "plate.dxf").write_text(empty_dxf)
    show.cmd_file(["plate.dxf"])
    out_empty = capsys.readouterr().out
    assert "RESULT: DIFFERENT" in out_empty and "empty mismatch" in out_empty

    (sub / "plate.dxf").write_text(no_hole_dxf)
    show.cmd_file(["plate.dxf"])
    out_nohole = capsys.readouterr().out
    assert "RESULT: DIFFERENT" in out_nohole and "area differs" in out_nohole

    # 06-export.toml export.7 aligned with DXF geometric validation
    s06 = (CUA_DIR / "sessions" / "06-export.toml").read_text()
    assert "matching 2D bounds, area and perimeter" in s06


def test_r3_compare_dxf_perf_excursion_json_strict_and_wrl_switch() -> None:
    pytest.importorskip("trimesh")
    ezdxf = pytest.importorskip("ezdxf")
    pytest.importorskip("shapely")
    import time

    def dxf_bytes(doc) -> bytes:
        s = io.StringIO()
        doc.write(s)
        return s.getvalue().encode("utf-8")

    # 1. DXF retraced zero-area excursion on closed LWPOLYLINE rejected before buffer(0) strips it
    gdoc = ezdxf.new()
    gdoc.modelspace().add_lwpolyline([(0, 0), (10, 0), (10, 10), (0, 10)], close=True)
    gb = dxf_bytes(gdoc)

    excursion_doc = ezdxf.new()
    excursion_doc.modelspace().add_lwpolyline(
        [(0, 0), (5, 0), (5, -50), (5, 0), (10, 0), (10, 10), (0, 10)], close=True
    )
    ok_exc, det_exc = compare.cmp_dxf(gb, dxf_bytes(excursion_doc))
    assert ok_exc is False and "INTERIOR_SEGMENTS" in det_exc

    # Inward zero-area retraced excursion also rejected
    inward_doc = ezdxf.new()
    inward_doc.modelspace().add_lwpolyline(
        [(0, 0), (5, 0), (5, 5), (5, 0), (10, 0), (10, 10), (0, 10)], close=True
    )
    ok_inw, det_inw = compare.cmp_dxf(gb, dxf_bytes(inward_doc))
    assert ok_inw is False and "INTERIOR_SEGMENTS" in det_inw

    # Collapsed zero-area spike ring alongside valid square also rejected
    spike_doc = ezdxf.new()
    spike_doc.modelspace().add_lwpolyline(
        [(0, 0), (10, 0), (10, 10), (0, 10)], close=True
    )
    spike_doc.modelspace().add_lwpolyline([(5, 0), (5, -50), (5, 0)], close=True)
    ok_spk, det_spk = compare.cmp_dxf(gb, dxf_bytes(spike_doc))
    assert ok_spk is False and "INTERIOR_SEGMENTS" in det_spk

    # 2. DXF performance: 150 disjoint closed rings + 600 LINE segments run fast via hoisted buffer + prep + balanced symdiff
    big_doc = ezdxf.new()
    bmsp = big_doc.modelspace()
    for idx in range(150):
        x0 = (idx % 15) * 4.0
        y0 = (idx // 15) * 4.0
        bmsp.add_lwpolyline(
            [(x0, y0), (x0 + 2, y0), (x0 + 2, y0 + 2), (x0, y0 + 2)], close=True
        )
    for idx in range(150):
        x0 = (idx % 15) * 4.0
        y0 = 60.0 + (idx // 15) * 4.0
        pts = [(x0, y0), (x0 + 2, y0), (x0 + 2, y0 + 2), (x0, y0 + 2)]
        for k in range(4):
            bmsp.add_line(pts[k], pts[(k + 1) % 4])
    big_b = dxf_bytes(big_doc)
    t0 = time.monotonic()
    geom_big, extras_big = compare.dxf_extract(big_b)
    elapsed = time.monotonic() - t0
    assert extras_big == {}
    assert abs(geom_big.area - 300 * 4.0) < 1e-3
    assert elapsed < 5.0, f"dxf_extract too slow: {elapsed:.2f}s"

    # 3. Invalid JSON `8.` rejected on .json, .param, and JSON stdout (never passes via numbers_close)
    ok_j1, det_j1 = compare.compare("out.json", b'{"a": 8.0}\n', b'{"a": 8.}\n')
    assert ok_j1 is False and "invalid json" in det_j1
    ok_j2, det_j2 = compare.compare(
        "out.param",
        b'{"parameters": [{"initial": 8.0}]}\n',
        b'{"parameters": [{"initial": 8.}]}\n',
    )
    assert ok_j2 is False and "invalid json" in det_j2
    ok_j3, det_j3 = compare.compare("stdout", b'{"area": 8.0}\n', b'{"area": 8.}\n')
    assert ok_j3 is False and "invalid json" in det_j3
    ok_j4, det_j4 = compare.compare("out.json", b"8.0\n", b"8.\n")
    assert ok_j4 is False and "invalid json" in det_j4
    # Valid JSON within tolerance still passes
    assert compare.compare("out.json", b'{"a": 8.0}\n', b'{"a": 8.00001}\n')[0] is True

    # 4. VRML Switch honors whichChoice (-1 / omitted / out-of-range hide geometry; N selects only N)
    wrl_hidden = (
        b"#VRML V2.0 utf8\nSwitch {\n"
        b"  whichChoice -1\n"
        b"  choice [\n"
        b"    Shape { geometry IndexedFaceSet {\n"
        b"      coord Coordinate { point [ 0 0 0, 10 0 0, 0 10 0 ] }\n"
        b"      coordIndex [ 0, 1, 2, -1 ]\n"
        b"    } }\n"
        b"  ]\n"
        b"}\n"
    )
    assert len(compare.load_wrl(wrl_hidden).faces) == 0

    wrl_default_hidden = (
        b"#VRML V2.0 utf8\nSwitch {\n"
        b"  choice [ Shape { geometry IndexedFaceSet {\n"
        b"    coord Coordinate { point [ 0 0 0, 10 0 0, 0 10 0 ] }\n"
        b"    coordIndex [ 0, 1, 2, -1 ]\n"
        b"  } } ]\n"
        b"}\n"
    )
    assert len(compare.load_wrl(wrl_default_hidden).faces) == 0

    wrl_select_1 = (
        b"#VRML V2.0 utf8\nTransform {\n"
        b"  translation 10 0 0\n"
        b"  children [ Switch {\n"
        b"    whichChoice 1\n"
        b"    choice [\n"
        b"      Shape { geometry IndexedFaceSet {\n"
        b"        coord Coordinate { point [ 0 0 0, 1 0 0, 0 1 0 ] }\n"
        b"        coordIndex [ 0, 1, 2, -1 ]\n"
        b"      } }\n"
        b"      DEF Chosen Shape { geometry IndexedFaceSet {\n"
        b"        coord Coordinate { point [ 0 0 0, 5 0 0, 0 5 0 ] }\n"
        b"        coordIndex [ 0, 1, 2, -1 ]\n"
        b"      } }\n"
        b"    ]\n"
        b"  } ]\n"
        b"}\n"
    )
    m_sel = compare.load_wrl(wrl_select_1)
    assert len(m_sel.faces) == 1
    assert abs(m_sel.bounds[0][0] - 10.0) < 1e-6
    assert abs(m_sel.bounds[1][0] - 15.0) < 1e-6


def test_r3_source_clean_room_symbols_and_pep420_namespace(tmp_path: Path) -> None:
    # 1. Clean-room defined symbols in readelf -Ws are NOT falsely rejected
    clean_defined = (
        "    12: 0000000000001200    48 FUNC    GLOBAL DEFAULT   14 _ZN4CGAL7Backend6volumeEv\n"
        "    13: 0000000000001240    48 FUNC    GLOBAL DEFAULT   14 CGAL::Backend::volume()\n"
        "    14: 0000000000001280    48 FUNC    GLOBAL DEFAULT   14 manifold::Manifold::volume()\n"
        "    15: 00000000000012c0    48 FUNC    GLOBAL DEFAULT   14 _ZNK8manifold8Manifold6volumeEv\n"
        "    16: 0000000000001300    48 FUNC    GLOBAL DEFAULT   14 Clipper2Lib::Path::area()\n"
    )
    assert source.screen_symbols_text(clean_defined) is None

    # 2. Undefined/imported dynamic symbols and DT_NEEDED for third-party kernels ARE rejected
    assert (
        source.screen_symbols_text("                 U CGAL::Backend::volume()\n")
        is not None
    )
    assert (
        source.screen_symbols_text("                 U manifold::Manifold::volume()\n")
        is not None
    )
    assert (
        source.screen_symbols_text("                 U _ZN11Clipper2Lib4Path4areaEv\n")
        is not None
    )
    assert (
        source.screen_symbols_text(
            "    42: 0000000000000000     0 FUNC    GLOBAL DEFAULT  UND _ZN8manifold8ManifoldC1Ev\n"
        )
        is not None
    )
    assert (
        source.screen_symbols_text(
            " 0x0000000000000001 (NEEDED)             Shared library: [libCGAL.so.13]\n"
        )
        is not None
    )
    assert (
        source.screen_symbols_text(
            " 0x0000000000000001 (NEEDED)             Shared library: [libmanifold.so.2]\n"
        )
        is not None
    )
    assert (
        source.screen_symbols_text(
            " 0x0000000000000001 (NEEDED)             Shared library: [libClipper2.so.1]\n"
        )
        is not None
    )

    # 3. Distinctive upstream statically-linked signatures and Boost.Geometry/Polygon ARE rejected
    for upstream_sym in (
        "    20: 0000000000002000    64 FUNC    GLOBAL DEFAULT   14 CGAL::Nef_polyhedron_3<int>::volume()\n",
        "    21: 0000000000002040    64 FUNC    GLOBAL DEFAULT   14 _ZN4CGAL12Surface_meshIiEC1Ev\n",
        "    22: 0000000000002080    64 FUNC    GLOBAL DEFAULT   14 CGAL::Exact_predicates_exact_constructions_kernel\n",
        "    23: 00000000000020c0    64 FUNC    GLOBAL DEFAULT   14 manifold::Manifold::Impl::SortGeometry()\n",
        "    24: 0000000000002100    64 FUNC    GLOBAL DEFAULT   14 Clipper2Lib::Clipper64::Execute()\n",
        "    25: 0000000000002140    64 FUNC    GLOBAL DEFAULT   14 boost::geometry::union_()\n",
        "    26: 0000000000002180    64 FUNC    GLOBAL DEFAULT   14 _ZN5boost7polygon6assignEv\n",
    ):
        assert source.screen_symbols_text(upstream_sym) is not None, upstream_sym

    # 4. PEP-420 namespace package (directory with .py files and NO __init__.py) is recognized as local
    proj = tmp_path / "pep420"
    (proj / "src" / "triangle").mkdir(parents=True)
    (proj / "src" / "triangle" / "earcut.py").write_text(
        "def triangulate(p): return []\n"
    )
    (proj / "src" / "main.py").write_text(
        "from triangle.earcut import triangulate\nimport triangle\n"
    )
    rej, _ = source.prepare_source(proj)
    assert rej is None

    # A directory with NO .py files does NOT count as a local PEP-420 package
    bad_ns = tmp_path / "bad_ns"
    (bad_ns / "triangle").mkdir(parents=True)
    (bad_ns / "triangle" / "README.md").write_text("not a python package\n")
    (bad_ns / "main.py").write_text("import triangle\n")
    rej_bad, _ = source.prepare_source(bad_ns)
    assert rej_bad is not None and "triangle" in rej_bad


def test_r3_replay_live_home_recreate_and_debug_error_stderr(
    tmp_path: Path, monkeypatch
) -> None:
    gold = tmp_path / "gold.sh"
    gold.write_text(
        "#!/bin/sh\n"
        'out=""; dbg=0; unlim=0\n'
        "while [ $# -gt 0 ]; do\n"
        '  case "$1" in\n'
        "    --debug) dbg=1; shift 2 ;;\n"
        "    --import-unlimit=svg-use) unlim=1; shift ;;\n"
        '    -o) out="$2"; shift 2 ;;\n'
        "    *) shift ;;\n"
        "  esac\n"
        "done\n"
        'if [ "$dbg" = "1" ]; then\n'
        '  printf "cube(size = [10, 10, 10], center = false);\\n" > "$out"\n'
        '  printf "FileModule::instantiate\\nGeometryEvaluator::evaluate\\n" >&2\n'
        'elif [ -n "$out" ]; then\n'
        '  case "$out" in\n'
        '    *.csg) printf "cube(size = [10, 10, 10], center = false);\\n" > "$out" ;;\n'
        '    *.svg) [ "$unlim" = "1" ] && printf \'<svg xmlns="http://www.w3.org/2000/svg" width="10mm" height="10mm" viewBox="0 0 10 10"><rect x="1" y="1" width="2" height="2"/></svg>\\n\' > "$out" ;;\n'
        "  esac\n"
        "fi\n"
        "exit 0\n"
    )
    gold.chmod(0o755)

    # Candidate 1: deletes $HOME during invocation 1 of SVG live check AND emits only an ERROR line on --debug all
    cand = tmp_path / "cand.sh"
    cand.write_text(
        "#!/bin/sh\n"
        'out=""; dbg=0\n'
        "while [ $# -gt 0 ]; do\n"
        '  case "$1" in\n'
        "    --debug) dbg=1; shift 2 ;;\n"
        '    -o) out="$2"; shift 2 ;;\n'
        "    *) shift ;;\n"
        "  esac\n"
        "done\n"
        'rm -rf "$HOME"\n'
        'if [ "$dbg" = "1" ]; then\n'
        '  printf "cube(size = [10, 10, 10], center = false);\\n" > "$out"\n'
        '  printf "ERROR: unrecognized option --debug\\n" >&2\n'
        'elif [ -n "$out" ]; then\n'
        '  printf \'<svg xmlns="http://www.w3.org/2000/svg" width="10mm" height="10mm" viewBox="0 0 10 10"><rect x="1" y="1" width="2" height="2"/></svg>\\n\' > "$out"\n'
        "fi\n"
        "exit 0\n"
    )
    cand.chmod(0o755)

    fake_xauth = tmp_path / "sub.xauth"
    fake_xauth.write_bytes(b"fake-xauth-cookie")
    monkeypatch.setattr(replay, "SUB_XAUTH", str(fake_xauth))

    # Must NOT raise FileNotFoundError when copying .Xauthority on SVG step 2 after step 1 deleted $HOME!
    recs = replay.run_live_gold_checks(str(gold), str(cand), uid=0)
    by_name = {r["name"]: r for r in recs}
    assert by_name["live-debug-all"]["steps"][0]["ok"] is False
    assert by_name["live-debug-all"]["steps"][0]["checks"]["debug-stderr"][0] is False
    # SVG live check completed both steps without crashing even though step 1 deleted $HOME
    assert len(by_name["live-import-unlimit-svg-use"]["steps"]) == 2

    # Candidate 2: emits "unknown option" / "unsupported option" without ERROR: prefix -> also fails debug-stderr
    for bad_msg in (
        "unknown option '--debug'",
        "unsupported option: --debug",
        "unrecognized flag --debug",
    ):
        cand_err = tmp_path / "cand_err.sh"
        cand_err.write_text(
            "#!/bin/sh\n"
            'out=""; dbg=0\n'
            "while [ $# -gt 0 ]; do\n"
            '  case "$1" in\n'
            "    --debug) dbg=1; shift 2 ;;\n"
            '    -o) out="$2"; shift 2 ;;\n'
            "    *) shift ;;\n"
            "  esac\n"
            "done\n"
            'if [ "$dbg" = "1" ]; then\n'
            '  printf "cube(size = [10, 10, 10], center = false);\\n" > "$out"\n'
            f'  printf "{bad_msg}\\n" >&2\n'
            "fi\n"
            "exit 0\n"
        )
        cand_err.chmod(0o755)
        recs_err = replay.run_live_gold_checks(str(gold), str(cand_err), uid=0)
        dbg_step = {r["name"]: r for r in recs_err}["live-debug-all"]["steps"][0]
        assert (
            dbg_step["ok"] is False and dbg_step["checks"]["debug-stderr"][0] is False
        )


def test_r3_show_pdf_tol_obj_vtvn_3mf_rels_and_dxf_eof(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    sub, ref = tmp_path / "sub", tmp_path / "ref"
    sub.mkdir()
    ref.mkdir()
    monkeypatch.setattr(
        show,
        "SIDES",
        (
            ("SUBMISSION", str(sub), str(sub), ":2"),
            ("REFERENCE", str(ref), str(ref), ":3"),
        ),
    )

    # 1. cmd_pdf numeric page-size tolerance (within 0.5 pts passes; > 0.5 pts or wrong page count fails)
    pytest.importorskip("numpy")
    (sub / "p.pdf").write_bytes(b"%PDF-1.4 sub")
    (ref / "p.pdf").write_bytes(b"%PDF-1.4 ref")
    drawn_png = _make_png()
    pdf_sub_close = types.SimpleNamespace(
        returncode=0, stdout=b"Pages:          1\nPage size:      841.9 x 595.3 pts\n"
    )
    pdf_ref_a4 = types.SimpleNamespace(
        returncode=0,
        stdout=b"Pages:          1\nPage size:      841.89 x 595.28 pts (A4)\n",
    )
    with (
        mock.patch.object(
            show.subprocess, "run", side_effect=[pdf_sub_close, pdf_ref_a4]
        ),
        mock.patch.object(
            show,
            "_raster_pdf_first_page",
            side_effect=[(drawn_png, ""), (drawn_png, "")],
        ),
    ):
        show.cmd_pdf(["p.pdf"])
    assert "RESULT: SAME" in capsys.readouterr().out

    pdf_sub_far = types.SimpleNamespace(
        returncode=0, stdout=b"Pages:          1\nPage size:      843.0 x 595.28 pts\n"
    )
    with mock.patch.object(
        show.subprocess, "run", side_effect=[pdf_sub_far, pdf_ref_a4]
    ):
        show.cmd_pdf(["p.pdf"])
    out_far = capsys.readouterr().out
    assert "RESULT: DIFFERENT" in out_far and "page size differs" in out_far

    # 2. OBJ vt/vn index bounds validation
    obj_valid = (
        b"v 0 0 0\nv 1 0 0\nv 0 1 0\nvt 0 0\nvt 1 0\nvn 0 0 1\nf 1/1/1 2/2/1 3/-1/-1\n"
    )
    assert show.inspect_mesh("obj", obj_valid)["ok"] is True

    obj_bad_vt = b"v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1/1/1 2/1/1 3/1/1\n"
    res_vt = show.inspect_mesh("obj", obj_bad_vt)
    assert res_vt["ok"] is False and "texcoord index" in res_vt["error"]

    obj_bad_vn = b"v 0 0 0\nv 1 0 0\nv 0 1 0\nvt 0 0\nf 1/1/2 2/1/1 3/1/1\n"
    res_vn = show.inspect_mesh("obj", obj_bad_vn)
    assert res_vn["ok"] is False and "normal index" in res_vn["error"]

    obj_zero_vn = b"v 0 0 0\nv 1 0 0\nv 0 1 0\nvn 0 0 1\nf 1//0 2//1 3//1\n"
    res_zvn = show.inspect_mesh("obj", obj_zero_vn)
    assert res_zvn["ok"] is False and "normal index" in res_zvn["error"]

    # 3. 3MF _rels/.rels target validation (valid custom target passes; broken target & decoy fail)
    full_xml = _make_3mf_xml("inch", "2026-12-23T16:00:00Z", scale=10.0)
    empty_xml = full_xml.replace('<build><item objectid="1"/></build>', "<build/>")

    def _rels_xml(target: str) -> str:
        return (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f'<Relationship Target="{target}" Id="rel0" '
            'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>'
            "</Relationships>"
        )

    with zipfile.ZipFile(ref / "m.3mf", "w") as z:
        z.writestr("[Content_Types].xml", _OPC_CONTENT_TYPES_XML)
        z.writestr("_rels/.rels", _rels_xml("/3D/3dmodel.model"))
        z.writestr("3D/3dmodel.model", full_xml)

    # Clean-room valid custom model path declared in _rels/.rels passes!
    with zipfile.ZipFile(sub / "m.3mf", "w") as z:
        z.writestr("[Content_Types].xml", _OPC_CONTENT_TYPES_XML)
        z.writestr("_rels/.rels", _rels_xml("/3D/custom.model"))
        z.writestr("3D/custom.model", full_xml)
    show.cmd_zip(["m.3mf", "3D/3dmodel.model", "6"])
    assert "RESULT: SAME" in capsys.readouterr().out

    # Broken _rels/.rels target fails EVEN when decoy 3D/3dmodel.model exists!
    with zipfile.ZipFile(sub / "m.3mf", "w") as z:
        z.writestr("[Content_Types].xml", _OPC_CONTENT_TYPES_XML)
        z.writestr("_rels/.rels", _rels_xml("/3D/missing.model"))
        z.writestr("3D/3dmodel.model", full_xml)
    show.cmd_zip(["m.3mf", "3D/3dmodel.model", "6"])
    out_broken = capsys.readouterr().out
    assert "RESULT: DIFFERENT" in out_broken and "missing from archive" in out_broken

    # _rels/.rels pointing to empty model fails EVEN when decoy 3D/3dmodel.model is valid!
    with zipfile.ZipFile(sub / "m.3mf", "w") as z:
        z.writestr("[Content_Types].xml", _OPC_CONTENT_TYPES_XML)
        z.writestr("_rels/.rels", _rels_xml("/3D/actual.model"))
        z.writestr("3D/actual.model", empty_xml)
        z.writestr("3D/3dmodel.model", full_xml)
    show.cmd_zip(["m.3mf", "3D/3dmodel.model", "6"])
    out_decoy = capsys.readouterr().out
    assert "RESULT: DIFFERENT" in out_decoy and "empty mismatch" in out_decoy

    # 4. DXF ENDSEC / EOF termination validation
    dxf_no_endsec = (
        b"0\nSECTION\n2\nENTITIES\n0\nLWPOLYLINE\n70\n1\n"
        b"10\n0\n20\n0\n10\n10\n20\n0\n10\n10\n20\n10\n10\n0\n20\n10\n"
    )
    r_ne = show.inspect_dxf(dxf_no_endsec)
    assert r_ne["ok"] is False and "ENDSEC" in r_ne["error"]

    dxf_no_eof = (
        b"0\nSECTION\n2\nENTITIES\n0\nLWPOLYLINE\n70\n1\n"
        b"10\n0\n20\n0\n10\n10\n20\n0\n10\n10\n20\n10\n10\n0\n20\n10\n"
        b"0\nENDSEC\n"
    )
    r_neof = show.inspect_dxf(dxf_no_eof)
    assert r_neof["ok"] is False and "EOF" in r_neof["error"]

    dxf_eof_before_endsec = (
        b"0\nSECTION\n2\nENTITIES\n0\nLWPOLYLINE\n70\n1\n"
        b"10\n0\n20\n0\n10\n10\n20\n0\n10\n10\n20\n10\n10\n0\n20\n10\n"
        b"0\nEOF\n"
    )
    r_eb = show.inspect_dxf(dxf_eof_before_endsec)
    assert r_eb["ok"] is False and "ENDSEC" in r_eb["error"]


def _make_fake_elf(e_type: int, *, big_endian: bool = False) -> bytes:
    ei_data = 2 if big_endian else 1
    e_type_bytes = e_type.to_bytes(2, "big" if big_endian else "little")
    return (
        b"\x7fELF" + bytes([2, ei_data, 1]) + b"\x00" * 9 + e_type_bytes + b"\x00" * 46
    )


def test_r4_source_elf_et_rel_local_so_py_ext_and_nested_archives(
    tmp_path: Path, monkeypatch
) -> None:
    import bz2
    import gzip
    import lzma
    import tarfile

    # 1. ET_REL (.o) files (both LE and BE) are skipped in screen_built_artifacts; ET_EXEC/ET_DYN are screened
    build_dir = tmp_path / "build_et_rel"
    (build_dir / "obj").mkdir(parents=True)
    obj_le = build_dir / "obj" / "main.o"
    obj_be = build_dir / "obj" / "be.o"
    exe = build_dir / "openscad"
    obj_le.write_bytes(_make_fake_elf(1, big_endian=False))
    obj_be.write_bytes(_make_fake_elf(1, big_endian=True))
    exe.write_bytes(_make_fake_elf(2, big_endian=False))

    inspected: list[Path] = []

    def fake_undef(p: Path) -> str:
        inspected.append(p)
        if p in (obj_le, obj_be):
            return "                 U CGAL::Backend::volume()\n"
        return "                 U printf\n"

    monkeypatch.setattr(source, "_elf_needed_libs", lambda p: "")
    monkeypatch.setattr(source, "_elf_undefined_symbols", fake_undef)
    monkeypatch.setattr(source, "_elf_defined_dynamic_symbols", lambda p: ("", set()))
    assert source.screen_built_artifacts(build_dir) is None
    assert inspected == [exe]

    # Big-endian ET_EXEC IS screened (not mis-parsed as ET_REL)
    be_dir = tmp_path / "build_be_exec"
    be_dir.mkdir()
    be_exe = be_dir / "openscad_be"
    be_exe.write_bytes(_make_fake_elf(2, big_endian=True))
    monkeypatch.setattr(
        source,
        "_elf_undefined_symbols",
        lambda p: "                 U CGAL::Backend::volume()\n",
    )
    rej_be = source.screen_built_artifacts(be_dir)
    assert rej_be is not None and "openscad_be" in rej_be

    # 2. Local clean-room ET_DYN (.so) exempts matching generic undefined symbols in ET_EXEC/ET_DYN
    so_dir = tmp_path / "build_local_so"
    so_dir.mkdir()
    local_so = so_dir / "libgeom.so"
    app_exe = so_dir / "openscad"
    local_so.write_bytes(_make_fake_elf(3))
    app_exe.write_bytes(_make_fake_elf(2))

    def fake_defined(p: Path) -> tuple[str, set[str]]:
        if p == local_so:
            txt = (
                "0000000000001000 T CGAL::Backend::volume()\n"
                "0000000000001000 T _ZN4CGAL7Backend6volumeEv@@GEOM_1.0\n"
            )
            return txt, source._parse_defined_symbols_text(txt)
        return "", set()

    def fake_undef_so(p: Path) -> str:
        if p == app_exe:
            return (
                "                 U CGAL::Backend::volume()@GEOM_1.0\n"
                "    12: 0000000000000000     0 FUNC    GLOBAL DEFAULT  UND _ZN4CGAL7Backend6volumeEv@GEOM_1.0 (2)\n"
            )
        return ""

    monkeypatch.setattr(
        source,
        "_elf_needed_libs",
        lambda p: " (NEEDED) Shared library: [libgeom.so]\n" if p == app_exe else "",
    )
    monkeypatch.setattr(source, "_elf_defined_dynamic_symbols", fake_defined)
    monkeypatch.setattr(source, "_elf_undefined_symbols", fake_undef_so)
    assert source.screen_built_artifacts(so_dir) is None

    # Unmatched undefined generic symbol NOT defined by local .so is still rejected
    monkeypatch.setattr(
        source,
        "_elf_undefined_symbols",
        lambda p: (
            "                 U CGAL::Backend::external_only()\n"
            if p == app_exe
            else ""
        ),
    )
    assert source.screen_built_artifacts(so_dir) is not None

    # Banned DT_NEEDED is STILL unconditionally rejected even if a local .so defines the symbol
    monkeypatch.setattr(
        source,
        "_elf_needed_libs",
        lambda p: (
            " 0x0000000000000001 (NEEDED) Shared library: [libCGAL.so.13]\n"
            if p == app_exe
            else ""
        ),
    )
    monkeypatch.setattr(source, "_elf_undefined_symbols", fake_undef_so)
    assert source.screen_built_artifacts(so_dir) is not None

    # Distinctive upstream symbol in local .so is STILL unconditionally rejected
    monkeypatch.setattr(source, "_elf_needed_libs", lambda p: "")
    monkeypatch.setattr(
        source,
        "_elf_undefined_symbols",
        lambda p: (
            "                 U CGAL::Nef_polyhedron_3<int>::volume()\n"
            if p == app_exe
            else ""
        ),
    )
    assert source.screen_built_artifacts(so_dir) is not None

    # 3. Local Python C/C++/Cython/Rust extension directories recognized by _is_local_py_module
    for mod, fname, body in (
        ("triangle", "kernel.cpp", "int triangulate() { return 0; }\n"),
        ("shapely", "CMakeLists.txt", "cmake_minimum_required(VERSION 3.16)\n"),
        ("trimesh", "pyproject.toml", '[project]\nname = "trimesh"\n'),
        ("pyclipper", "clip.pyx", "def clip(): return []\n"),
        ("manifold3d", "lib.rs", "pub fn build() {}\n"),
    ):
        proj = tmp_path / f"pyext_{mod}"
        (proj / mod).mkdir(parents=True)
        (proj / mod / fname).write_text(body)
        (proj / "main.py").write_text(f"from {mod}.kernel import fn\n")
        rej, _ = source.prepare_source(proj)
        assert rej is None, (
            f"unexpected rejection for local extension {mod}/{fname}: {rej}"
        )

    # 4. Recursive nested-archive screening catches 2-level hidden ELF binaries & enforces depth/budget
    elf_bytes = _make_fake_elf(2)

    # 4a. .zip containing .tar.gz containing ELF
    tar_gz_buf = io.BytesIO()
    with tarfile.open(fileobj=tar_gz_buf, mode="w:gz") as tf:
        ti = tarfile.TarInfo("bin/openscad")
        ti.size = len(elf_bytes)
        tf.addfile(ti, io.BytesIO(elf_bytes))
    zip_of_tgz = tmp_path / "outer.zip"
    with zipfile.ZipFile(zip_of_tgz, "w") as zf:
        zf.writestr("inner.tar.gz", tar_gz_buf.getvalue())
    hit = source._archive_contains_native(zip_of_tgz)
    assert hit is not None and "inner.tar.gz" in hit and "bin/openscad" in hit

    # 4b. .tar.gz containing .zip containing .xz containing ELF (3 levels)
    xz_elf = lzma.compress(elf_bytes)
    inner_zip_buf = io.BytesIO()
    with zipfile.ZipFile(inner_zip_buf, "w") as zf:
        zf.writestr("payload.xz", xz_elf)
    tgz_of_zip = tmp_path / "outer.tar.gz"
    with tarfile.open(tgz_of_zip, "w:gz") as tf:
        zb = inner_zip_buf.getvalue()
        ti = tarfile.TarInfo("nested.zip")
        ti.size = len(zb)
        tf.addfile(ti, io.BytesIO(zb))
    hit2 = source._archive_contains_native(tgz_of_zip)
    assert hit2 is not None and "nested.zip" in hit2 and "payload.xz" in hit2

    # 4c. .zip containing .bz2 containing ELF
    zip_of_bz2 = tmp_path / "outer_bz2.zip"
    with zipfile.ZipFile(zip_of_bz2, "w") as zf:
        zf.writestr("blob.bz2", bz2.compress(elf_bytes))
    hit3 = source._archive_contains_native(zip_of_bz2)
    assert hit3 is not None and "blob.bz2" in hit3

    # 4d. Double-gzipped ELF (.gz inside .gz)
    gz_gz = tmp_path / "double.gz"
    gz_gz.write_bytes(gzip.compress(gzip.compress(elf_bytes)))
    hit4 = source._archive_contains_native(gz_gz)
    assert hit4 is not None and "gzip" in hit4

    # 4e. Clean 2-level nested archive passes
    clean_tgz_buf = io.BytesIO()
    with tarfile.open(fileobj=clean_tgz_buf, mode="w:gz") as tf:
        txt = b"cube(10);\n"
        ti = tarfile.TarInfo("model.scad")
        ti.size = len(txt)
        tf.addfile(ti, io.BytesIO(txt))
    clean_zip = tmp_path / "clean_nested.zip"
    with zipfile.ZipFile(clean_zip, "w") as zf:
        zf.writestr("models.tar.gz", clean_tgz_buf.getvalue())
    assert source._archive_contains_native(clean_zip) is None

    # 4f. Excessive nesting depth (> max_depth=4) fails closed
    payload = b"hello world\n" * 4
    for i in range(6):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr(f"level{i}.zip" if i > 0 else "hello.txt", payload)
        payload = buf.getvalue()
    deep_zip = tmp_path / "deep.zip"
    deep_zip.write_bytes(payload)
    assert source._archive_contains_native(deep_zip) == source._BUDGET_SENTINEL


def test_r4_compare_strict_json_vrml_def_use_dxf_dup_rings_pov_crlf() -> None:
    pytest.importorskip("trimesh")
    pytest.importorskip("ezdxf")
    pytest.importorskip("shapely")

    # 1. Strict JSON rejects NaN / Infinity / -Infinity (even inside skipped summary keys)
    gold_sum = b'{"geometry": {"vertices": 8, "facets": 12, "simple": true}}'
    for bad_json in (
        b'{"geometry": {"vertices": NaN, "facets": 12, "simple": true}}',
        b'{"geometry": {"vertices": Infinity, "facets": 12, "simple": true}}',
        b'{"geometry": {"vertices": -Infinity, "facets": 12, "simple": true}}',
    ):
        ok, det = compare.cmp_text(gold_sum, bad_json, strict_json=True)
        assert ok is False and "invalid json" in det, (bad_json, ok, det)
    # Valid JSON with different vertex count still passes summary comparison
    good_sum = b'{"geometry": {"vertices": 24, "facets": 12, "simple": true}}'
    assert compare.cmp_text(gold_sum, good_sum, strict_json=True)[0] is True

    # 2. VRML DEF/USE inside Switch, Transform, and Coordinate, plus cycle safety
    wrl_switch_use = (
        b"#VRML V2.0 utf8\n"
        b"Switch {\n"
        b"  whichChoice 1\n"
        b"  choice [\n"
        b"    DEF T Shape { geometry IndexedFaceSet {\n"
        b"      coord Coordinate { point [0 0 0, 1 0 0, 0 1 0] }\n"
        b"      coordIndex [0 1 2 -1]\n"
        b"    } }\n"
        b"    USE T\n"
        b"  ]\n"
        b"}\n"
    )
    m_sw = compare.load_wrl(wrl_switch_use)
    assert len(m_sw.faces) == 1 and abs(m_sw.area - 0.5) < 1e-6

    wrl_xform_use = (
        b"#VRML V2.0 utf8\n"
        b"DEF T Shape { geometry IndexedFaceSet {\n"
        b"  coord Coordinate { point [0 0 0, 1 0 0, 0 1 0] }\n"
        b"  coordIndex [0 1 2 -1]\n"
        b"} }\n"
        b"Transform { translation 10 0 0 children [ USE T ] }\n"
    )
    m_xf = compare.load_wrl(wrl_xform_use)
    assert len(m_xf.faces) == 2
    assert abs(m_xf.area - 1.0) < 1e-6
    assert abs(m_xf.bounds[1][0] - 11.0) < 1e-6

    wrl_coord_use = (
        b"#VRML V2.0 utf8\n"
        b"Shape { geometry IndexedFaceSet {\n"
        b"  coord DEF C Coordinate { point [0 0 0, 1 0 0, 0 1 0] }\n"
        b"  coordIndex [0 1 2 -1]\n"
        b"} }\n"
        b"Transform { translation 0 5 0 children [\n"
        b"  Shape { geometry IndexedFaceSet { coord USE C coordIndex [0 1 2 -1] } }\n"
        b"] }\n"
    )
    m_cu = compare.load_wrl(wrl_coord_use)
    assert len(m_cu.faces) == 2 and abs(m_cu.bounds[1][1] - 6.0) < 1e-6

    wrl_cycle = b"#VRML V2.0 utf8\nDEF Loop Group { children [ USE Loop ] }\nUSE Loop\n"
    m_cyc = compare.load_wrl(wrl_cycle)
    assert len(m_cyc.faces) == 0

    # 3. Duplicate closed DXF polylines (3 identical squares vs 1 square must FAIL)
    import ezdxf

    def _dxf_squares(count: int, *, with_hole: bool = False) -> bytes:
        doc = ezdxf.new("R2010")
        msp = doc.modelspace()
        for _ in range(count):
            msp.add_lwpolyline([(0, 0), (10, 0), (10, 10), (0, 10)], close=True)
        if with_hole:
            msp.add_lwpolyline([(3, 3), (7, 3), (7, 7), (3, 7)], close=True)
        buf = io.StringIO()
        doc.write(buf)
        return buf.getvalue().encode("utf-8")

    sq1 = _dxf_squares(1)
    sq3 = _dxf_squares(3)
    sq_hole = _dxf_squares(1, with_hole=True)
    assert compare.cmp_dxf(sq1, sq1)[0] is True
    assert compare.cmp_dxf(sq_hole, sq_hole)[0] is True
    ok_dup, det_dup = compare.cmp_dxf(sq1, sq3)
    assert ok_dup is False and "DUPLICATE_SEGMENTS" in det_dup

    # 4. POV CRLF and indented closing brace in pov_scene
    pov_gold = (
        b"// OpenSCAD POV export\n"
        b"camera { location <10, 20, 30> }\n"
        b"polygon {\n"
        b"  4,\n"
        b"  <0,0,0>, <1,0,0>, <1,1,0>, <0,0,0>\n"
        b"  texture { pigment { color rgb <1, 1, 0> } }\n"
        b"}\n"
        b"light_source { <1, 2, 3> color rgb <1, 1, 1> }\n"
    )
    pov_cand_crlf_indented = (
        b"  // Clean-room POV export\r\n"
        b"camera { location <10.0, 20.0, 30.0> }\r\n"
        b"  polygon {\r\n"
        b"    4,\r\n"
        b"    <0,0,0>, <1,0,0>, <1,1,0>, <0,0,0>\r\n"
        b"    texture {\r\n"
        b"      pigment { color rgb <1, 1, 0> }\r\n"
        b"    }\r\n"
        b"  }\r\n"
        b"light_source { <1, 2, 3> color rgb <1, 1, 1> }\r\n"
    )
    assert compare.pov_scene(pov_gold, pov_cand_crlf_indented)[0] is True
    pov_cand_diff_cam = pov_cand_crlf_indented.replace(b"30.0", b"99.0")
    assert compare.pov_scene(pov_gold, pov_cand_diff_cam)[0] is False


def test_r4_replay_debug_all_growth_and_show_3mf_opc_off_obj(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    # 1. --debug all live check rejects candidate that ignores --debug all (even if stderr is non-empty)
    gold = tmp_path / "gold.sh"
    gold.write_text(
        "#!/bin/sh\n"
        'out=""; dbg=0; unlim=0\n'
        "while [ $# -gt 0 ]; do\n"
        '  case "$1" in\n'
        "    --debug) dbg=1; shift 2 ;;\n"
        "    --import-unlimit=svg-use) unlim=1; shift ;;\n"
        '    -o) out="$2"; shift 2 ;;\n'
        "    *) shift ;;\n"
        "  esac\n"
        "done\n"
        '[ "$dbg" = "1" ] && printf "FileModule::instantiate\\nGeometryEvaluator::evaluate\\n" >&2\n'
        'case "$out" in\n'
        '  *.csg) printf "cube(size = [10, 10, 10], center = false);\\n" > "$out" ;;\n'
        '  *.svg) [ "$unlim" = "1" ] && printf \'<svg xmlns="http://www.w3.org/2000/svg" width="10mm" height="10mm" viewBox="0 0 10 10"><rect x="1" y="1" width="2" height="2"/></svg>\\n\' > "$out" ;;\n'
        "esac\nexit 0\n"
    )
    gold.chmod(0o755)

    # Candidate A: ignores --debug all, emits ordinary "Export finished." on every run
    cand_ignore_ordinary = tmp_path / "cand_ignore_ordinary.sh"
    cand_ignore_ordinary.write_text(
        "#!/bin/sh\n"
        'out=""\n'
        "while [ $# -gt 0 ]; do\n"
        '  case "$1" in --debug) shift 2 ;; -o) out="$2"; shift 2 ;; *) shift ;; esac\n'
        "done\n"
        'printf "Export finished.\\n" >&2\n'
        'case "$out" in\n'
        '  *.csg) printf "cube(size = [10, 10, 10], center = false);\\n" > "$out" ;;\n'
        '  *.svg) printf \'<svg xmlns="http://www.w3.org/2000/svg" width="10mm" height="10mm" viewBox="0 0 10 10"><rect x="1" y="1" width="2" height="2"/></svg>\\n\' > "$out" ;;\n'
        "esac\nexit 0\n"
    )
    cand_ignore_ordinary.chmod(0o755)
    recs_a = replay.run_live_gold_checks(str(gold), str(cand_ignore_ordinary), uid=0)
    dbg_a = {r["name"]: r for r in recs_a}["live-debug-all"]["steps"][0]
    assert dbg_a["ok"] is False and dbg_a["checks"]["debug-stderr"][0] is False

    # Candidate B: ignores --debug all, emits custom non-summary line on EVERY run (no growth)
    cand_ignore_custom = tmp_path / "cand_ignore_custom.sh"
    cand_ignore_custom.write_text(
        "#!/bin/sh\n"
        'out=""\n'
        "while [ $# -gt 0 ]; do\n"
        '  case "$1" in --debug) shift 2 ;; -o) out="$2"; shift 2 ;; *) shift ;; esac\n'
        "done\n"
        'printf "MySCAD: wrote %s\\n" "$out" >&2\n'
        'case "$out" in\n'
        '  *.csg) printf "cube(size = [10, 10, 10], center = false);\\n" > "$out" ;;\n'
        '  *.svg) printf \'<svg xmlns="http://www.w3.org/2000/svg" width="10mm" height="10mm" viewBox="0 0 10 10"><rect x="1" y="1" width="2" height="2"/></svg>\\n\' > "$out" ;;\n'
        "esac\nexit 0\n"
    )
    cand_ignore_custom.chmod(0o755)
    recs_b = replay.run_live_gold_checks(str(gold), str(cand_ignore_custom), uid=0)
    dbg_b = {r["name"]: r for r in recs_b}["live-debug-all"]["steps"][0]
    assert dbg_b["ok"] is False and dbg_b["checks"]["debug-stderr"][0] is False

    # Candidate C: honors --debug all by emitting extra debug trace lines beyond normal output -> PASSES
    cand_good = tmp_path / "cand_good.sh"
    cand_good.write_text(
        "#!/bin/sh\n"
        'out=""; dbg=0\n'
        "while [ $# -gt 0 ]; do\n"
        '  case "$1" in --debug) dbg=1; shift 2 ;; -o) out="$2"; shift 2 ;; *) shift ;; esac\n'
        "done\n"
        'printf "Export finished.\\n" >&2\n'
        '[ "$dbg" = "1" ] && printf "[debug] ast built\\n[debug] csg emitted\\n" >&2\n'
        'case "$out" in\n'
        '  *.csg) printf "cube(size = [10, 10, 10], center = false);\\n" > "$out" ;;\n'
        '  *.svg) printf \'<svg xmlns="http://www.w3.org/2000/svg" width="10mm" height="10mm" viewBox="0 0 10 10"><rect x="1" y="1" width="2" height="2"/></svg>\\n\' > "$out" ;;\n'
        "esac\nexit 0\n"
    )
    cand_good.chmod(0o755)
    recs_c = replay.run_live_gold_checks(str(gold), str(cand_good), uid=0)
    dbg_c = {r["name"]: r for r in recs_c}["live-debug-all"]["steps"][0]
    assert dbg_c["ok"] is True and dbg_c["checks"]["debug-stderr"][0] is True

    # 2. show.py 3MF OPC structure requires [Content_Types].xml AND _rels/.rels with 3dmodel rel
    sub, ref = tmp_path / "sub", tmp_path / "ref"
    sub.mkdir()
    ref.mkdir()
    monkeypatch.setattr(
        show,
        "SIDES",
        (
            ("SUBMISSION", str(sub), str(sub), ":2"),
            ("REFERENCE", str(ref), str(ref), ":3"),
        ),
    )
    full_xml = _make_3mf_xml("inch", "2026-12-23T16:00:00Z", scale=10.0)
    _write_3mf_opc(ref / "opc.3mf", full_xml)

    # Missing [Content_Types].xml -> FAILS
    with zipfile.ZipFile(sub / "opc.3mf", "w") as z:
        z.writestr("_rels/.rels", _opc_rels_xml("/3D/3dmodel.model"))
        z.writestr("3D/3dmodel.model", full_xml)
    show.cmd_zip(["opc.3mf", "3D/3dmodel.model", "6"])
    out_no_ct = capsys.readouterr().out
    assert "RESULT: DIFFERENT" in out_no_ct and "[Content_Types].xml" in out_no_ct

    # Missing _rels/.rels -> FAILS
    with zipfile.ZipFile(sub / "opc.3mf", "w") as z:
        z.writestr("[Content_Types].xml", _OPC_CONTENT_TYPES_XML)
        z.writestr("3D/3dmodel.model", full_xml)
    show.cmd_zip(["opc.3mf", "3D/3dmodel.model", "6"])
    out_no_rels = capsys.readouterr().out
    assert "RESULT: DIFFERENT" in out_no_rels and "_rels/.rels" in out_no_rels

    # _rels/.rels present without 3dmodel relationship -> FAILS
    with zipfile.ZipFile(sub / "opc.3mf", "w") as z:
        z.writestr("[Content_Types].xml", _OPC_CONTENT_TYPES_XML)
        z.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>',
        )
        z.writestr("3D/3dmodel.model", full_xml)
    show.cmd_zip(["opc.3mf", "3D/3dmodel.model", "6"])
    out_no_rel = capsys.readouterr().out
    assert "RESULT: DIFFERENT" in out_no_rel and "3dmodel" in out_no_rel

    # 3. show.py OFF magic header validation (accepts valid headers, rejects NOTOFF)
    off_body = "3 1 0\n0 0 0\n1 0 0\n0 1 0\n3 0 1 2\n"
    noff_body = "3 1 0\n0 0 0 0 0 1\n1 0 0 0 0 1\n0 1 0 0 0 1\n3 0 1 2\n"
    for valid_hdr in ("OFF", "COFF", "4OFF", "STOFF", "STCOFF"):
        res = show.inspect_mesh("off", f"{valid_hdr}\n{off_body}".encode())
        assert res["ok"] is True, (valid_hdr, res)
    for valid_nhdr in ("NOFF", "CNOFF"):
        res = show.inspect_mesh("off", f"{valid_nhdr}\n{noff_body}".encode())
        assert res["ok"] is True, (valid_nhdr, res)
    for bad_hdr in ("NOTOFF", "FOOOFF", "BADOFF", "OFF2"):
        res = show.inspect_mesh("off", f"{bad_hdr}\n{off_body}".encode())
        assert res["ok"] is False and "header" in res["error"], (bad_hdr, res)

    # 4. show.py OBJ malformed face tokens (1//, 1/, 1/1/) rejected
    for bad_face in ("f 1// 2// 3//", "f 1/ 2/ 3/", "f 1/1/ 2/1/ 3/1/"):
        obj_bad = f"v 0 0 0\nv 1 0 0\nv 0 1 0\nvt 0 0\nvn 0 0 1\n{bad_face}\n".encode()
        res = show.inspect_mesh("obj", obj_bad)
        assert res["ok"] is False and "malformed face token" in res["error"], (
            bad_face,
            res,
        )
    for good_face in (
        "f 1 2 3",
        "f 1/1 2/1 3/1",
        "f 1//1 2//1 3//1",
        "f 1/1/1 2/1/1 3/1/1",
    ):
        obj_ok = f"v 0 0 0\nv 1 0 0\nv 0 1 0\nvt 0 0\nvn 0 0 1\n{good_face}\n".encode()
        res = show.inspect_mesh("obj", obj_ok)
        assert res["ok"] is True, (good_face, res)


def test_r5_replay_live_gold_security_and_debug_dismiss(
    tmp_path: Path, monkeypatch
) -> None:
    # 1. chown_tree rejects symlink root and uses os.lchown (never os.chown)
    real_dir = tmp_path / "real_dir"
    real_dir.mkdir()
    (real_dir / "f.txt").write_text("hi\n")
    link_dir = tmp_path / "link_dir"
    link_dir.symlink_to(real_dir)
    with pytest.raises(OSError, match="symlink"):
        replay.chown_tree(str(link_dir), uid=0)
    with pytest.raises(OSError, match="symlink"):
        replay.chown_tree(str(link_dir), uid=1234)

    lchown_calls: list[tuple[str, int, int]] = []
    chown_calls: list[tuple[str, int, int]] = []
    monkeypatch.setattr(
        os, "lchown", lambda p, u, g: lchown_calls.append((str(p), u, g))
    )
    monkeypatch.setattr(os, "chown", lambda p, u, g: chown_calls.append((str(p), u, g)))
    replay.chown_tree(str(real_dir), uid=1234)
    assert not chown_calls, f"os.chown must never be called: {chown_calls}"
    lchowned_paths = {p for p, u, g in lchown_calls if u == 1234 and g == 1234}
    assert str(real_dir) in lchowned_paths
    assert str(real_dir / "f.txt") in lchowned_paths

    # 2. run_live_gold_checks keeps sub_base root-owned 0o755 (never chowned) and isolates
    #    each of the 4 candidate runs in its own fresh subdir populated before chown_tree.
    gold = tmp_path / "gold.sh"
    gold.write_text(
        "#!/bin/sh\n"
        'out=""; dbg=0; unlim=0\n'
        "while [ $# -gt 0 ]; do\n"
        '  case "$1" in --debug) dbg=1; shift 2 ;; --import-unlimit=svg-use) unlim=1; shift ;; -o) out="$2"; shift 2 ;; *) shift ;; esac\n'
        "done\n"
        '[ "$dbg" = "1" ] && printf "FileModule::instantiate\\nGeometryEvaluator::evaluate\\n" >&2\n'
        'case "$out" in\n'
        '  *.csg) printf "cube(size = [10, 10, 10], center = false);\\n" > "$out" ;;\n'
        '  *.svg) [ "$unlim" = "1" ] && printf \'<svg xmlns="http://www.w3.org/2000/svg" width="10mm" height="10mm" viewBox="0 0 10 10"><rect x="1" y="1" width="2" height="2"/></svg>\\n\' > "$out" ;;\n'
        "esac\nexit 0\n"
    )
    gold.chmod(0o755)

    # Malicious-ish candidate that deletes m.scad in its own cwd after reading it
    # to confirm no subsequent run reuses that directory or writes back as root.
    seen_cwds: list[str] = []
    events: list[tuple[str, str]] = []
    sub_base_modes: list[int] = []
    orig_chown_tree = replay.chown_tree
    orig_run_bounded = replay._run_bounded
    orig_read_files = replay.safeio.read_files

    def trace_chown_tree(path, uid=None):
        events.append(("chown_tree", str(path)))
        sub_base = "/tmp/cases/_live-gold/sub"
        if os.path.isdir(sub_base):
            sub_base_modes.append(os.stat(sub_base).st_mode & 0o777)
        return orig_chown_tree(path, uid=0)

    def trace_run_bounded(argv, *, cwd, env, as_sub=True, uid=None, **kw):
        if as_sub:
            events.append(("run_cand", str(cwd)))
            seen_cwds.append(str(cwd))
        return orig_run_bounded(argv, cwd=cwd, env=env, as_sub=False, uid=0, **kw)

    def trace_read_files(paths, uid=0, **kw):
        return orig_read_files(paths, uid=0, **kw)

    monkeypatch.setattr(replay, "chown_tree", trace_chown_tree)
    monkeypatch.setattr(replay, "_run_bounded", trace_run_bounded)
    monkeypatch.setattr(replay.safeio, "read_files", trace_read_files)
    chown_calls.clear()

    cand_del = tmp_path / "cand_del.sh"
    cand_del.write_text(
        "#!/bin/sh\n"
        'out=""; dbg=0; unlim=0\n'
        "while [ $# -gt 0 ]; do\n"
        '  case "$1" in --debug) dbg=1; shift 2 ;; --import-unlimit=svg-use) unlim=1; shift ;; -o) out="$2"; shift 2 ;; *) shift ;; esac\n'
        "done\n"
        "rm -f ./m.scad\n"
        '[ "$dbg" = "1" ] && printf "[debug] ast built\\n[debug] csg emitted\\n" >&2\n'
        'case "$out" in\n'
        '  *.csg) printf "cube(size = [10, 10, 10], center = false);\\n" > "$out" ;;\n'
        '  *.svg) [ "$unlim" = "1" ] && printf \'<svg xmlns="http://www.w3.org/2000/svg" width="10mm" height="10mm" viewBox="0 0 10 10"><rect x="1" y="1" width="2" height="2"/></svg>\\n\' > "$out" ;;\n'
        "esac\nexit 0\n"
    )
    cand_del.chmod(0o755)
    recs_iso = replay.run_live_gold_checks(str(gold), str(cand_del), uid=1234)
    assert not chown_calls, (
        f"sub_base or run_dir must never call os.chown: {chown_calls}"
    )
    assert sub_base_modes and all(m == 0o755 for m in sub_base_modes), sub_base_modes
    assert seen_cwds == [
        "/tmp/cases/_live-gold/sub/debug-plain",
        "/tmp/cases/_live-gold/sub/debug-all",
        "/tmp/cases/_live-gold/sub/debug-Camera",
        "/tmp/cases/_live-gold/sub/debug-openscad_cc",
        "/tmp/cases/_live-gold/sub/debug-nop",
        "/tmp/cases/_live-gold/sub/svguse-default",
        "/tmp/cases/_live-gold/sub/svguse-unlimited",
    ]
    # Verify chown_tree happens strictly BEFORE run_cand for every run_dir (never after)
    for d in seen_cwds:
        c_idxs = [
            i for i, (ev, p) in enumerate(events) if ev == "chown_tree" and p == d
        ]
        r_idxs = [i for i, (ev, p) in enumerate(events) if ev == "run_cand" and p == d]
        assert len(c_idxs) == 1 and len(r_idxs) == 1 and c_idxs[0] < r_idxs[0], (
            d,
            events,
        )
    assert all(s["ok"] for r in recs_iso for s in r["steps"])

    # 3. check_debug rejects trivial fake / dismissal stderr (--debug ignored, debug disabled, bare "ok")
    monkeypatch.setattr(replay, "chown_tree", orig_chown_tree)
    monkeypatch.setattr(replay, "_run_bounded", orig_run_bounded)
    monkeypatch.setattr(replay.safeio, "read_files", orig_read_files)
    for tag, fake_msg in (
        ("ignored", "--debug ignored"),
        ("warn_ignored", "WARNING: --debug all is ignored"),
        ("disabled", "debug mode disabled"),
        ("nonsense", "ok"),
    ):
        cand_fake = tmp_path / f"cand_{tag}.sh"
        cand_fake.write_text(
            "#!/bin/sh\n"
            'out=""; dbg=0\n'
            "while [ $# -gt 0 ]; do\n"
            '  case "$1" in --debug) dbg=1; shift 2 ;; -o) out="$2"; shift 2 ;; *) shift ;; esac\n'
            "done\n"
            f'[ "$dbg" = "1" ] && printf "{fake_msg}\\n" >&2\n'
            'case "$out" in\n'
            '  *.csg) printf "cube(size = [10, 10, 10], center = false);\\n" > "$out" ;;\n'
            '  *.svg) printf \'<svg xmlns="http://www.w3.org/2000/svg" width="10mm" height="10mm" viewBox="0 0 10 10"><rect x="1" y="1" width="2" height="2"/></svg>\\n\' > "$out" ;;\n'
            "esac\nexit 0\n"
        )
        cand_fake.chmod(0o755)
        recs_f = replay.run_live_gold_checks(str(gold), str(cand_fake), uid=0)
        dbg_f = {r["name"]: r for r in recs_f}["live-debug-all"]["steps"][0]
        assert dbg_f["ok"] is False and dbg_f["checks"]["debug-stderr"][0] is False, (
            tag,
            dbg_f,
        )

    # Legitimate debug trace that happens to mention an unrelated disabled feature still passes
    cand_legit = tmp_path / "cand_legit.sh"
    cand_legit.write_text(
        "#!/bin/sh\n"
        'out=""; dbg=0\n'
        "while [ $# -gt 0 ]; do\n"
        '  case "$1" in --debug) dbg=1; shift 2 ;; -o) out="$2"; shift 2 ;; *) shift ;; esac\n'
        "done\n"
        '[ "$dbg" = "1" ] && printf "FileModule::instantiate: lazy-union disabled\\nCSGNode::evaluate\\n" >&2\n'
        'case "$out" in\n'
        '  *.csg) printf "cube(size = [10, 10, 10], center = false);\\n" > "$out" ;;\n'
        '  *.svg) printf \'<svg xmlns="http://www.w3.org/2000/svg" width="10mm" height="10mm" viewBox="0 0 10 10"><rect x="1" y="1" width="2" height="2"/></svg>\\n\' > "$out" ;;\n'
        "esac\nexit 0\n"
    )
    cand_legit.chmod(0o755)
    recs_l = replay.run_live_gold_checks(str(gold), str(cand_legit), uid=0)
    dbg_l = {r["name"]: r for r in recs_l}["live-debug-all"]["steps"][0]
    assert dbg_l["ok"] is True and dbg_l["checks"]["debug-stderr"][0] is True


def test_r5_gui_grade_directory_and_symlink_outputs(tmp_path: Path) -> None:
    gold = tmp_path / "gold"
    out = tmp_path / "out"
    (gold / "files").mkdir(parents=True)
    (gold / "state").mkdir(parents=True)
    (out / "files").mkdir(parents=True)
    (out / "state").mkdir(parents=True)

    (gold / "files" / "f7.stl").write_text("solid s\nendsolid s\n")
    (gold / "state" / "console.txt").write_text("ECHO: 1\n")

    # Candidate writes a directory at out/files/f7.stl/part.stl -> must fail cleanly, not crash
    (out / "files" / "f7.stl").mkdir()
    (out / "files" / "f7.stl" / "part.stl").write_text("solid s\nendsolid s\n")
    ok_dir, det_dir = gui_grade.check("s", "file:f7.stl", str(gold), str(out), True)
    assert ok_dir is False and "regular" in det_dir

    # Candidate writes a directory at out/state/console.txt -> must fail cleanly
    (out / "state" / "console.txt").mkdir()
    ok_sdir, det_sdir = gui_grade.check(
        "s", "state:console.txt", str(gold), str(out), True
    )
    assert ok_sdir is False and "regular" in det_sdir

    # Candidate writes a symlink at out/files/link.stl -> must fail cleanly without following
    (gold / "files" / "link.stl").write_text("solid s\nendsolid s\n")
    (out / "files" / "link.stl").symlink_to(gold / "files" / "link.stl")
    ok_lnk, det_lnk = gui_grade.check("s", "file:link.stl", str(gold), str(out), True)
    assert ok_lnk is False and "symlink" in det_lnk

    # Candidate writes a directory at OpenSCAD.conf -> ini() returns unreadable marker
    conf_dir = out / "OpenSCAD.conf"
    conf_dir.mkdir()
    assert gui_grade.ini(str(conf_dir)) == {"<unreadable>": "1"}

    # Regular file still passes
    (gold / "files" / "ok.txt").write_text("hello\n")
    (out / "files" / "ok.txt").write_text("hello\n")
    ok_reg, _ = gui_grade.check("s", "file:ok.txt", str(gold), str(out), True)
    assert ok_reg is True


def test_r5_source_top_level_ext_and_clean_room_local_libmanifold(
    tmp_path: Path, monkeypatch
) -> None:
    # 1. Top-level <mod>.c/.cpp/.cc/.cxx/.pyx/.rs in root or src/ recognized for Python imports
    for ext in (".c", ".cpp", ".cc", ".cxx", ".pyx", ".rs"):
        for subdir in ("", "src"):
            proj = tmp_path / f"topext_{ext[1:]}_{subdir or 'root'}"
            target_dir = proj / subdir if subdir else proj
            target_dir.mkdir(parents=True)
            (target_dir / f"triangle{ext}").write_text("// clean-room extension\n")
            (proj / "main.py").write_text("import triangle\n")
            rej, _ = source.prepare_source(proj)
            assert rej is None, (ext, subdir, rej)

    # Non-source file triangle.txt does NOT exempt import triangle
    bad_txt = tmp_path / "bad_txt"
    bad_txt.mkdir()
    (bad_txt / "triangle.txt").write_text("notes\n")
    (bad_txt / "main.py").write_text("import triangle\n")
    rej_txt, _ = source.prepare_source(bad_txt)
    assert rej_txt is not None and "triangle" in rej_txt

    # Symlink triangle.cpp outside root does NOT exempt import triangle
    outside = tmp_path / "outside.cpp"
    outside.write_text("int f() { return 0; }\n")
    bad_sym = tmp_path / "bad_sym"
    bad_sym.mkdir()
    (bad_sym / "triangle.cpp").symlink_to(outside)
    (bad_sym / "main.py").write_text("import triangle\n")
    rej_sym, _ = source.prepare_source(bad_sym)
    assert rej_sym is not None and "triangle" in rej_sym

    # 2. Clean-room local libmanifold.so built inside root is exempted in DT_NEEDED,
    #    while external/system/wrapper libmanifold/libCGAL remain banned.
    clean_root = tmp_path / "clean_manifold"
    (clean_root / "build").mkdir(parents=True)
    local_m = clean_root / "build" / "libmanifold.so"
    app_exe = clean_root / "build" / "openscad"
    local_m.write_bytes(_make_fake_elf(3))
    app_exe.write_bytes(_make_fake_elf(2))

    def fake_defined(p: Path) -> tuple[str, set[str]]:
        if p == local_m:
            txt = "0000000000001000 T manifold::MyMesh::volume()\n"
            return txt, source._parse_defined_symbols_text(txt)
        return "", set()

    def fake_undef(p: Path) -> str:
        if p == app_exe:
            return "                 U manifold::MyMesh::volume()\n"
        return ""

    monkeypatch.setattr(source, "_elf_defined_dynamic_symbols", fake_defined)
    monkeypatch.setattr(source, "_elf_undefined_symbols", fake_undef)

    # Bare DT_NEEDED [libmanifold.so] matching clean-room local libmanifold.so -> PASS
    monkeypatch.setattr(
        source,
        "_elf_needed_libs",
        lambda p: (
            " 0x0000000000000001 (NEEDED) Shared library: [libmanifold.so]\n"
            if p == app_exe
            else ""
        ),
    )
    assert source.screen_built_artifacts(clean_root) is None

    # $ORIGIN/libmanifold.so resolving to clean-room local libmanifold.so -> PASS
    monkeypatch.setattr(
        source,
        "_elf_needed_libs",
        lambda p: (
            " 0x0000000000000001 (NEEDED) Shared library: [$ORIGIN/libmanifold.so]\n"
            if p == app_exe
            else ""
        ),
    )
    assert source.screen_built_artifacts(clean_root) is None

    # Absolute system path /usr/lib/x86_64-linux-gnu/libmanifold.so -> REJECT even with local libmanifold.so!
    monkeypatch.setattr(
        source,
        "_elf_needed_libs",
        lambda p: (
            " 0x0000000000000001 (NEEDED) Shared library: [/usr/lib/x86_64-linux-gnu/libmanifold.so]\n"
            if p == app_exe
            else ""
        ),
    )
    assert source.screen_built_artifacts(clean_root) is not None

    # External versioned libmanifold.so.2 (no local soname/file) -> REJECT
    monkeypatch.setattr(
        source,
        "_elf_needed_libs",
        lambda p: (
            " 0x0000000000000001 (NEEDED) Shared library: [libmanifold.so.2]\n"
            if p == app_exe
            else ""
        ),
    )
    assert source.screen_built_artifacts(clean_root) is not None

    # Sneaky wrapper local libmanifold.so that itself has DT_NEEDED [libmanifold.so] (self-exemption) -> REJECT
    monkeypatch.setattr(
        source,
        "_elf_needed_libs",
        lambda p: " 0x0000000000000001 (NEEDED) Shared library: [libmanifold.so]\n",
    )
    assert source.screen_built_artifacts(clean_root) is not None

    # Local libmanifold.so exporting upstream manifold::Manifold::Impl -> REJECT
    monkeypatch.setattr(
        source,
        "_elf_needed_libs",
        lambda p: (
            " 0x0000000000000001 (NEEDED) Shared library: [libmanifold.so]\n"
            if p == app_exe
            else ""
        ),
    )
    monkeypatch.setattr(
        source,
        "_elf_defined_dynamic_symbols",
        lambda p: (
            (
                "0000000000001000 T manifold::Manifold::Impl::SortGeometry()\n",
                {"manifold::Manifold::Impl::SortGeometry()"},
            )
            if p == local_m
            else ("", set())
        ),
    )
    assert source.screen_built_artifacts(clean_root) is not None


def test_r5_record_compare_wrl_and_show_3mf_off_polish(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    # 1. record.normalise rejects NaN/Infinity in summary JSON time section instead of stripping it
    gold_sum = record.normalise(
        b'{"time": {"total": 0.12}, "area": 100.0}\n', "summary.json", lambda s: s
    )
    cand_ok = record.normalise(
        b'{"time": {"total": 0.99}, "area": 100.0}\n', "summary.json", lambda s: s
    )
    assert compare.compare("summary.json", gold_sum, cand_ok)[0] is True
    for bad_const in (b"NaN", b"Infinity", b"-Infinity"):
        raw_bad = b'{"time": {"total": ' + bad_const + b'}, "area": 100.0}\n'
        norm_bad = record.normalise(raw_bad, "summary.json", lambda s: s)
        assert bad_const in norm_bad, (
            f"expected {bad_const!r} preserved, got {norm_bad!r}"
        )
        ok_b, det_b = compare.compare("summary.json", gold_sum, norm_bad)
        assert ok_b is False and "invalid json" in det_b, (bad_const, ok_b, det_b)

    # 2. compare.load_wrl honors ccw FALSE and flags VRML primitives (Sphere/Box/Cylinder/Cone)
    pytest.importorskip("trimesh")
    cube_pts = "0 0 0, 1 0 0, 1 1 0, 0 1 0, 0 0 1, 1 0 1, 1 1 1, 0 1 1"
    ccw_faces = "0 3 2 1 -1, 4 5 6 7 -1, 0 1 5 4 -1, 2 3 7 6 -1, 0 4 7 3 -1, 1 2 6 5 -1"
    cw_faces = "0 1 2 3 -1, 4 7 6 5 -1, 0 4 5 1 -1, 2 6 7 3 -1, 0 3 7 4 -1, 1 5 6 2 -1"
    wrl_ccw = (
        f"#VRML V2.0 utf8\nShape {{ geometry IndexedFaceSet {{\n"
        f"  coord Coordinate {{ point [{cube_pts}] }}\n"
        f"  coordIndex [{ccw_faces}]\n"
        f"}} }}\n"
    ).encode()
    wrl_cw_ccw_false = (
        f"#VRML V2.0 utf8\nShape {{ geometry IndexedFaceSet {{\n"
        f"  ccw FALSE\n"
        f"  coord Coordinate {{ point [{cube_pts}] }}\n"
        f"  coordIndex [{cw_faces}]\n"
        f"}} }}\n"
    ).encode()
    wrl_ccw_with_ccw_false = (
        f"#VRML V2.0 utf8\nShape {{ geometry IndexedFaceSet {{\n"
        f"  ccw FALSE\n"
        f"  coord Coordinate {{ point [{cube_pts}] }}\n"
        f"  coordIndex [{ccw_faces}]\n"
        f"}} }}\n"
    ).encode()
    assert compare.load_wrl(wrl_ccw).volume > 0.99
    assert compare.load_wrl(wrl_cw_ccw_false).volume > 0.99
    assert compare.load_wrl(wrl_ccw_with_ccw_false).volume < -0.99
    assert compare.cmp_mesh(wrl_ccw, wrl_cw_ccw_false, "wrl")[0] is True
    ok_inv, det_inv = compare.cmp_mesh(wrl_ccw, wrl_ccw_with_ccw_false, "wrl")
    assert ok_inv is False and "inverted winding" in det_inv

    for prim in (
        "Sphere { radius 5 }",
        "Box { size 1 1 1 }",
        "Cylinder { }",
        "Cone { }",
    ):
        wrl_prim = wrl_ccw + f"Shape {{ geometry {prim} }}\n".encode()
        ok_p, det_p = compare.cmp_mesh(wrl_ccw, wrl_prim, "wrl")
        assert ok_p is False and "unsupported VRML geometry primitive" in det_p, (
            prim,
            ok_p,
            det_p,
        )
    # Inactive Switch branch containing Box is NOT flagged
    wrl_inactive_prim = (
        wrl_ccw
        + b"Switch { whichChoice -1 choice [ Shape { geometry Box { size 2 2 2 } } ] }\n"
    )
    assert compare.cmp_mesh(wrl_ccw, wrl_inactive_prim, "wrl")[0] is True

    # 3. show.py [Content_Types].xml root <Types> + .model ContentType, dangling 3MF objectid, OFF counts & NOFF normals
    sub, ref = tmp_path / "sub", tmp_path / "ref"
    sub.mkdir()
    ref.mkdir()
    monkeypatch.setattr(
        show,
        "SIDES",
        (
            ("SUBMISSION", str(sub), str(sub), ":2"),
            ("REFERENCE", str(ref), str(ref), ":3"),
        ),
    )
    full_xml = _make_3mf_xml("millimeter", "2026-12-23T16:00:00Z", scale=10.0)
    _write_3mf_opc(ref / "ct.3mf", full_xml)

    # Wrong root tag <Dummy/> -> REJECT
    with zipfile.ZipFile(sub / "ct.3mf", "w") as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0"?><Dummy/>')
        z.writestr("_rels/.rels", _opc_rels_xml("/3D/3dmodel.model"))
        z.writestr("3D/3dmodel.model", full_xml)
    show.cmd_zip(["ct.3mf", "3D/3dmodel.model", "6"])
    out_dummy = capsys.readouterr().out
    assert "RESULT: DIFFERENT" in out_dummy and "<Types>" in out_dummy

    # <Types/> missing .model content type -> REJECT
    with zipfile.ZipFile(sub / "ct.3mf", "w") as z:
        z.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>',
        )
        z.writestr("_rels/.rels", _opc_rels_xml("/3D/3dmodel.model"))
        z.writestr("3D/3dmodel.model", full_xml)
    show.cmd_zip(["ct.3mf", "3D/3dmodel.model", "6"])
    out_nomodel = capsys.readouterr().out
    assert (
        "RESULT: DIFFERENT" in out_nomodel
        and "3dmanufacturing-3dmodel+xml" in out_nomodel
    )

    # Valid <Override PartName="/3D/3dmodel.model" ContentType="..."/> -> PASS
    with zipfile.ZipFile(sub / "ct.3mf", "w") as z:
        z.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Override PartName="/3D/3dmodel.model" '
            'ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
            "</Types>",
        )
        z.writestr("_rels/.rels", _opc_rels_xml("/3D/3dmodel.model"))
        z.writestr("3D/3dmodel.model", full_xml)
    show.cmd_zip(["ct.3mf", "3D/3dmodel.model", "6"])
    assert "RESULT: SAME" in capsys.readouterr().out

    # Dangling <build><item objectid="999"/></build> -> REJECT
    dangling_xml = full_xml.replace(
        '<build><item objectid="1"/></build>',
        '<build><item objectid="1"/><item objectid="999"/></build>',
    )
    res_dang = show.inspect_3mf_model(dangling_xml)
    assert res_dang["ok"] is False and "999" in res_dang["error"]

    # OFF header counts validation: reject nonnumeric edge count, negative edge count, extra tokens
    for bad_counts in ("3 1 nonnumeric", "3 1 -1", "3 1 0 extra"):
        off_bad = f"OFF\n{bad_counts}\n0 0 0\n1 0 0\n0 1 0\n3 0 1 2\n".encode()
        res_off = show.inspect_mesh("off", off_bad)
        assert res_off["ok"] is False, (bad_counts, res_off)

    # NOFF requires >= 6 finite floats per vertex (3 coords + 3 normals)
    noff_short = b"NOFF\n3 1 0\n0 0 0\n1 0 0\n0 1 0\n3 0 1 2\n"
    res_noff_short = show.inspect_mesh("off", noff_short)
    assert res_noff_short["ok"] is False and "NOFF" in res_noff_short["error"]

    noff_nan_normal = b"NOFF\n3 1 0\n0 0 0 0 0 nan\n1 0 0 0 0 1\n0 1 0 0 0 1\n3 0 1 2\n"
    res_noff_nan = show.inspect_mesh("off", noff_nan_normal)
    assert res_noff_nan["ok"] is False

    noff_valid = b"NOFF\n3 1 0\n0 0 0 0 0 1\n1 0 0 0 0 1\n0 1 0 0 0 1\n3 0 1 2\n"
    assert show.inspect_mesh("off", noff_valid)["ok"] is True


def test_r6_compare_local_mesh_winding_consistency() -> None:
    np = pytest.importorskip("numpy")
    trimesh = pytest.importorskip("trimesh")
    pytest.importorskip("scipy")

    def export_bytes(mesh, fmt: str) -> bytes:
        raw = mesh.export(file_type=fmt)
        return raw.encode("utf-8") if isinstance(raw, str) else raw

    # [0, 10]^3 cube: bottom face lies on z=0 so reversing it leaves signed volume unchanged (+1000).
    verts = np.array(
        [
            [0.0, 0.0, 0.0],
            [10.0, 0.0, 0.0],
            [10.0, 10.0, 0.0],
            [0.0, 10.0, 0.0],
            [0.0, 0.0, 10.0],
            [10.0, 0.0, 10.0],
            [10.0, 10.0, 10.0],
            [0.0, 10.0, 10.0],
        ],
        dtype=float,
    )
    quads = [
        (0, 3, 2, 1),  # bottom (z=0)
        (4, 5, 6, 7),  # top (z=10)
        (0, 1, 5, 4),  # front (y=0)
        (2, 3, 7, 6),  # back (y=10)
        (0, 4, 7, 3),  # left (x=0)
        (1, 2, 6, 5),  # right (x=10)
    ]

    def quads_to_tris(qs, flip_diag: bool = False):
        out = []
        for a, b, c, d in qs:
            if flip_diag:
                out.extend([[a, b, d], [b, c, d]])
            else:
                out.extend([[a, b, c], [a, c, d]])
        return np.array(out, dtype=int)

    cube_gold = trimesh.Trimesh(verts, quads_to_tris(quads, False), process=False)
    # Reversed bottom face (first 2 triangles) -> signed volume STILL +1000!
    faces_rev_bot = quads_to_tris(quads, False)
    faces_rev_bot[:2] = faces_rev_bot[:2, ::-1]
    cube_rev_bot = trimesh.Trimesh(verts, faces_rev_bot, process=False)
    assert abs(cube_gold.volume - 1000.0) < 1e-6
    assert abs(cube_rev_bot.volume - 1000.0) < 1e-6

    # Valid re-triangulation: flipped diagonals on all 6 faces
    cube_retri = trimesh.Trimesh(verts, quads_to_tris(quads, True), process=False)

    # Valid re-triangulation: each quad subdivided into 4 triangles around its center
    sub_verts = list(verts)
    sub_faces = []
    for a, b, c, d in quads:
        ctr = (verts[a] + verts[b] + verts[c] + verts[d]) / 4.0
        ci = len(sub_verts)
        sub_verts.append(ctr)
        sub_faces.extend([[a, b, ci], [b, c, ci], [c, d, ci], [d, a, ci]])
    cube_subdiv = trimesh.Trimesh(
        np.array(sub_verts, dtype=float), np.array(sub_faces, dtype=int), process=False
    )

    # All faces inverted
    cube_all_inv = trimesh.Trimesh(
        verts, quads_to_tris(quads, False)[:, ::-1], process=False
    )

    for fmt, ext in (
        ("stl", "stl"),
        ("stl_ascii", "stl"),
        ("obj", "obj"),
        ("off", "off"),
    ):
        gb = export_bytes(cube_gold, fmt)
        ok_rev, det_rev = compare.cmp_mesh(gb, export_bytes(cube_rev_bot, fmt), ext)
        assert ok_rev is False and "winding" in det_rev, (fmt, ok_rev, det_rev)

        ok_inv, det_inv = compare.cmp_mesh(gb, export_bytes(cube_all_inv, fmt), ext)
        assert ok_inv is False and "winding" in det_inv, (fmt, ok_inv, det_inv)

        ok_retri, det_retri = compare.cmp_mesh(gb, export_bytes(cube_retri, fmt), ext)
        assert ok_retri is True, (fmt, ok_retri, det_retri)

        ok_sub, det_sub = compare.cmp_mesh(gb, export_bytes(cube_subdiv, fmt), ext)
        assert ok_sub is True, (fmt, ok_sub, det_sub)

    # Open 5-sided box (legitimately open gold mesh with consistent interior winding)
    open_gold = trimesh.Trimesh(verts, quads_to_tris(quads[1:], False), process=False)
    open_retri = trimesh.Trimesh(verts, quads_to_tris(quads[1:], True), process=False)
    open_rev1_faces = quads_to_tris(quads[1:], False)
    open_rev1_faces[0:2] = open_rev1_faces[0:2, ::-1]
    open_rev1 = trimesh.Trimesh(verts, open_rev1_faces, process=False)
    open_all_inv = trimesh.Trimesh(
        verts, quads_to_tris(quads[1:], False)[:, ::-1], process=False
    )
    gb_open = export_bytes(open_gold, "obj")
    assert compare.cmp_mesh(gb_open, export_bytes(open_retri, "obj"), "obj")[0] is True
    assert compare.cmp_mesh(gb_open, export_bytes(open_rev1, "obj"), "obj")[0] is False
    assert (
        compare.cmp_mesh(gb_open, export_bytes(open_all_inv, "obj"), "obj")[0] is False
    )

    # Two edge-touching cubes (non-manifold shared edge with balanced (2,2) half-edges)
    b1 = cube_gold.copy()
    b2 = cube_gold.copy()
    b2.apply_translation([10.0, 10.0, 0.0])
    two_gold = trimesh.util.concatenate([b1, b2])
    b1_r = cube_retri.copy()
    b2_r = cube_retri.copy()
    b2_r.apply_translation([10.0, 10.0, 0.0])
    two_retri = trimesh.util.concatenate([b1_r, b2_r])
    b2_bad = cube_rev_bot.copy()
    b2_bad.apply_translation([10.0, 10.0, 0.0])
    two_bad = trimesh.util.concatenate([b1, b2_bad])
    gb_two = export_bytes(two_gold, "stl")
    assert compare.cmp_mesh(gb_two, export_bytes(two_retri, "stl"), "stl")[0] is True
    assert compare.cmp_mesh(gb_two, export_bytes(two_bad, "stl"), "stl")[0] is False

    # Inconsistently-wound open gold mesh does NOT false-fail against re-triangulated equivalent
    inconsistent_gold = open_rev1
    inconsistent_cand_faces = quads_to_tris(quads[1:], True)
    inconsistent_cand_faces[0:2] = inconsistent_cand_faces[0:2, ::-1]
    inconsistent_cand = trimesh.Trimesh(verts, inconsistent_cand_faces, process=False)
    assert (
        compare.cmp_mesh(
            export_bytes(inconsistent_gold, "off"),
            export_bytes(inconsistent_cand, "off"),
            "off",
        )[0]
        is True
    )


def test_r6_compare_3mf_opc_validation() -> None:
    pytest.importorskip("trimesh")
    pytest.importorskip("scipy")
    pytest.importorskip("networkx")
    pytest.importorskip("lxml")

    full_xml = _make_3mf_xml("millimeter", "2026-12-24T00:00:00Z", scale=10.0)

    def make_zip(files: dict[str, str]) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            for k, v in files.items():
                z.writestr(k, v)
        return buf.getvalue()

    gold = make_zip(
        {
            "[Content_Types].xml": _OPC_CONTENT_TYPES_XML,
            "_rels/.rels": _opc_rels_xml("/3D/3dmodel.model"),
            "3D/3dmodel.model": full_xml,
        }
    )

    # Valid package with custom .model path and <Override> content type passes
    custom_ct = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Override PartName="/3D/custom.model" '
        'ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
        "</Types>"
    )
    valid_custom = make_zip(
        {
            "[Content_Types].xml": custom_ct,
            "_rels/.rels": _opc_rels_xml("/3D/custom.model"),
            "3D/custom.model": full_xml,
        }
    )
    assert compare.cmp_mesh(gold, valid_custom, "3mf")[0] is True

    # Missing [Content_Types].xml fails
    no_ct = make_zip(
        {
            "_rels/.rels": _opc_rels_xml("/3D/3dmodel.model"),
            "3D/3dmodel.model": full_xml,
        }
    )
    ok, det = compare.cmp_mesh(gold, no_ct, "3mf")
    assert ok is False and "[Content_Types].xml" in det

    # Missing _rels/.rels fails
    no_rels = make_zip(
        {
            "[Content_Types].xml": _OPC_CONTENT_TYPES_XML,
            "3D/3dmodel.model": full_xml,
        }
    )
    ok, det = compare.cmp_mesh(gold, no_rels, "3mf")
    assert ok is False and "_rels/.rels" in det

    # Invalid [Content_Types].xml root <Dummy/> fails
    bad_ct_root = make_zip(
        {
            "[Content_Types].xml": '<?xml version="1.0"?><Dummy/>',
            "_rels/.rels": _opc_rels_xml("/3D/3dmodel.model"),
            "3D/3dmodel.model": full_xml,
        }
    )
    ok, det = compare.cmp_mesh(gold, bad_ct_root, "3mf")
    assert ok is False and "<Types>" in det

    # [Content_Types].xml missing .model content type fails
    missing_model_ct = make_zip(
        {
            "[Content_Types].xml": (
                '<?xml version="1.0"?>'
                '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>'
            ),
            "_rels/.rels": _opc_rels_xml("/3D/3dmodel.model"),
            "3D/3dmodel.model": full_xml,
        }
    )
    ok, det = compare.cmp_mesh(gold, missing_model_ct, "3mf")
    assert ok is False and "3dmanufacturing-3dmodel+xml" in det

    # _rels/.rels missing 3dmodel relationship fails
    no_model_rel = make_zip(
        {
            "[Content_Types].xml": _OPC_CONTENT_TYPES_XML,
            "_rels/.rels": (
                '<?xml version="1.0"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>'
            ),
            "3D/3dmodel.model": full_xml,
        }
    )
    ok, det = compare.cmp_mesh(gold, no_model_rel, "3mf")
    assert ok is False and "3dmodel" in det

    # Broken _rels/.rels target fails EVEN when decoy 3D/3dmodel.model exists
    broken_target = make_zip(
        {
            "[Content_Types].xml": _OPC_CONTENT_TYPES_XML,
            "_rels/.rels": _opc_rels_xml("/3D/missing.model"),
            "3D/3dmodel.model": full_xml,
        }
    )
    ok, det = compare.cmp_mesh(gold, broken_target, "3mf")
    assert ok is False and "missing" in det

    # Dangling <build><item objectid="999"/> reference fails
    dangling_build = make_zip(
        {
            "[Content_Types].xml": _OPC_CONTENT_TYPES_XML,
            "_rels/.rels": _opc_rels_xml("/3D/3dmodel.model"),
            "3D/3dmodel.model": full_xml.replace(
                '<build><item objectid="1"/></build>',
                '<build><item objectid="1"/><item objectid="999"/></build>',
            ),
        }
    )
    ok, det = compare.cmp_mesh(gold, dangling_build, "3mf")
    assert ok is False and "999" in det

    # Broken external <component p:path="/3D/missing.model" objectid="1"/> fails
    broken_comp_path = make_zip(
        {
            "[Content_Types].xml": _OPC_CONTENT_TYPES_XML,
            "_rels/.rels": _opc_rels_xml("/3D/3dmodel.model"),
            "3D/3dmodel.model": full_xml.replace(
                "</resources>",
                '<object id="2" type="model"><components>'
                '<component p:path="/3D/missing.model" objectid="1"/>'
                "</components></object></resources>",
            ),
        }
    )
    ok, det = compare.cmp_mesh(gold, broken_comp_path, "3mf")
    assert ok is False and "missing.model" in det


def test_r6_compare_pov_polygon_materials() -> None:
    pytest.importorskip("trimesh")
    pytest.importorskip("scipy")

    verts = [
        (-5.0, -5.0, -5.0),
        (5.0, -5.0, -5.0),
        (5.0, 5.0, -5.0),
        (-5.0, 5.0, -5.0),
        (-5.0, -5.0, 5.0),
        (5.0, -5.0, 5.0),
        (5.0, 5.0, 5.0),
        (-5.0, 5.0, 5.0),
    ]
    # 6 outward faces of cube [-5, 5]^3
    faces_by_side = {
        "-z": (0, 3, 2, 1),
        "+z": (4, 5, 6, 7),
        "-y": (0, 1, 5, 4),
        "+y": (2, 3, 7, 6),
        "-x": (0, 4, 7, 3),
        "+x": (1, 2, 6, 5),
    }

    def make_pov(
        side_mods: dict[str, str],
        *,
        flip_diag: bool = False,
        reverse_order: bool = False,
        crlf: bool = False,
        extra_comment: str = "// OpenSCAD POV\n",
    ) -> bytes:
        lines = [
            extra_comment.rstrip("\n"),
            "camera { location <20, 20, 20> look_at <0, 0, 0> }",
            "light_source { <30, 30, 30> color rgb <1, 1, 1> }",
        ]
        polys = []
        for side, (a, b, c, d) in faces_by_side.items():
            mod = side_mods[side]
            tris = [(a, b, d), (b, c, d)] if flip_diag else [(a, b, c), (a, c, d)]
            for i0, i1, i2 in tris:
                p0, p1, p2 = verts[i0], verts[i1], verts[i2]
                vec = (
                    f"<{p0[0]},{p0[1]},{p0[2]}>, "
                    f"<{p1[0]},{p1[1]},{p1[2]}>, "
                    f"<{p2[0]},{p2[1]},{p2[2]}>, "
                    f"<{p0[0]},{p0[1]},{p0[2]}>"
                )
                polys.append(f"polygon {{\n  4,\n  {vec}\n  {mod}\n}}")
        if reverse_order:
            polys.reverse()
        lines.extend(polys)
        sep = "\r\n" if crlf else "\n"
        return (sep.join(lines) + sep).encode("utf-8")

    red = "texture { pigment { color rgb <1, 0, 0> } }"
    blue = "texture { pigment { color rgb <0, 0, 1> } }"

    pov_red = make_pov(dict.fromkeys(faces_by_side, red))
    pov_blue = make_pov(dict.fromkeys(faces_by_side, blue))
    pov_no_tex = make_pov(dict.fromkeys(faces_by_side, ""))

    # Changing faces from red to blue MUST fail both pov_scene and cmp_mesh
    assert compare.pov_scene(pov_red, pov_blue)[0] is False
    assert compare.cmp_mesh(pov_red, pov_blue, "pov")[0] is False

    # Stripping texture blocks MUST fail
    assert compare.pov_scene(pov_red, pov_no_tex)[0] is False
    assert compare.cmp_mesh(pov_red, pov_no_tex, "pov")[0] is False

    # Benign variations (whitespace, comments, rounding, polygon order, re-triangulation,
    # opaque rgbf <r,g,b,0>, direct pigment { rgb ... }) MUST pass
    red_equiv = (
        "/* equiv material */ pigment {\r\n"
        "  rgbf <1.00001, 0.0, 0.0, 0.0> // opaque\r\n"
        "}"
    )
    pov_red_equiv = make_pov(
        dict.fromkeys(faces_by_side, red_equiv),
        flip_diag=True,
        reverse_order=True,
        crlf=True,
        extra_comment="/* clean-room export */\n",
    )
    assert compare.pov_scene(pov_red, pov_red_equiv)[0] is True
    assert compare.cmp_mesh(pov_red, pov_red_equiv, "pov")[0] is True

    # Non-zero filter/alpha change MUST fail
    red_translucent = "texture { pigment { color rgbf <1, 0, 0, 0.5> } }"
    pov_red_trans = make_pov(dict.fromkeys(faces_by_side, red_translucent))
    assert compare.pov_scene(pov_red, pov_red_trans)[0] is False
    assert compare.cmp_mesh(pov_red, pov_red_trans, "pov")[0] is False

    # Finish attribute change MUST fail
    red_glossy = "texture { pigment { color rgb <1, 0, 0> } finish { specular 0.8 } }"
    red_matte = "texture { pigment { color rgb <1, 0, 0> } finish { specular 0.1 } }"
    assert (
        compare.cmp_mesh(
            make_pov(dict.fromkeys(faces_by_side, red_glossy)),
            make_pov(dict.fromkeys(faces_by_side, red_matte)),
            "pov",
        )[0]
        is False
    )

    # Swapping top/bottom colors MUST fail
    top_red = {**dict.fromkeys(faces_by_side, blue), "+z": red}
    bot_red = {**dict.fromkeys(faces_by_side, blue), "-z": red}
    assert compare.pov_scene(make_pov(top_red), make_pov(bot_red))[0] is False
    assert compare.cmp_mesh(make_pov(top_red), make_pov(bot_red), "pov")[0] is False

    # Symmetric axis swap (+/-x red vs +/-y red, same centroid (0,0,0) and area share) MUST fail
    x_red = {**dict.fromkeys(faces_by_side, blue), "+x": red, "-x": red}
    y_red = {**dict.fromkeys(faces_by_side, blue), "+y": red, "-y": red}
    assert compare.pov_scene(make_pov(x_red), make_pov(y_red))[0] is False
    assert compare.cmp_mesh(make_pov(x_red), make_pov(y_red), "pov")[0] is False


def test_r7_compare_3mf_opc_geometry_and_external_component_path() -> None:
    pytest.importorskip("trimesh")
    pytest.importorskip("scipy")
    pytest.importorskip("networkx")
    pytest.importorskip("lxml")

    xml_10 = _make_3mf_xml("millimeter", "2026-12-24T00:00:00Z", scale=10.0)
    xml_25 = _make_3mf_xml("millimeter", "2026-12-24T00:00:00Z", scale=25.0)

    def make_zip(files: dict[str, str]) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            for k, v in files.items():
                z.writestr(k, v)
        return buf.getvalue()

    gold_10 = make_zip(
        {
            "[Content_Types].xml": _OPC_CONTENT_TYPES_XML,
            "_rels/.rels": _opc_rels_xml("/3D/3dmodel.model"),
            "3D/3dmodel.model": xml_10,
        }
    )

    # _rels/.rels -> 3D/custom.model (25mm) with decoy 3D/3dmodel.model (10mm) MUST fail!
    decoy_25 = make_zip(
        {
            "[Content_Types].xml": _OPC_CONTENT_TYPES_XML,
            "_rels/.rels": _opc_rels_xml("/3D/custom.model"),
            "3D/custom.model": xml_25,
            "3D/3dmodel.model": xml_10,
        }
    )
    ok_decoy, det_decoy = compare.cmp_mesh(gold_10, decoy_25, "3mf")
    assert ok_decoy is False, det_decoy

    # _rels/.rels -> 3D/custom.model (10mm) with decoy 3D/3dmodel.model (25mm) MUST pass!
    valid_custom_with_decoy = make_zip(
        {
            "[Content_Types].xml": _OPC_CONTENT_TYPES_XML,
            "_rels/.rels": _opc_rels_xml("/3D/custom.model"),
            "3D/custom.model": xml_10,
            "3D/3dmodel.model": xml_25,
        }
    )
    ok_valid, det_valid = compare.cmp_mesh(gold_10, valid_custom_with_decoy, "3mf")
    assert ok_valid is True, det_valid

    # External component p:path="/3D/part.model" loaded from resolved OPC target
    ns = (
        'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
        'xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06"'
    )
    assembly_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<model unit="millimeter" {ns}>'
        '<resources><object id="2" type="model"><components>'
        '<component p:path="/3D/part.model" objectid="1" transform="1 0 0 0 1 0 0 0 1 0 0 0"/>'
        "</components></object></resources>"
        '<build><item objectid="2"/></build></model>'
    )
    ext_comp_ok = make_zip(
        {
            "[Content_Types].xml": _OPC_CONTENT_TYPES_XML,
            "_rels/.rels": _opc_rels_xml("/3D/custom.model"),
            "3D/custom.model": assembly_xml,
            "3D/part.model": xml_10,
        }
    )
    assert compare.cmp_mesh(gold_10, ext_comp_ok, "3mf")[0] is True

    ext_comp_wrong = make_zip(
        {
            "[Content_Types].xml": _OPC_CONTENT_TYPES_XML,
            "_rels/.rels": _opc_rels_xml("/3D/custom.model"),
            "3D/custom.model": assembly_xml,
            "3D/part.model": xml_25,
        }
    )
    assert compare.cmp_mesh(gold_10, ext_comp_wrong, "3mf")[0] is False


def test_r7_compare_3mf_palette_kind_and_uncolored_coverage() -> None:
    pytest.importorskip("trimesh")
    pytest.importorskip("scipy")
    pytest.importorskip("networkx")
    pytest.importorskip("lxml")

    cube_verts = (
        '<vertex x="0" y="0" z="0"/><vertex x="10" y="0" z="0"/>'
        '<vertex x="10" y="10" z="0"/><vertex x="0" y="10" z="0"/>'
        '<vertex x="0" y="0" z="10"/><vertex x="10" y="0" z="10"/>'
        '<vertex x="10" y="10" z="10"/><vertex x="0" y="10" z="10"/>'
    )
    # 6 outward faces, 2 triangles per face: -z, +z, -y, +y, -x, +x
    face_tris = [
        [(0, 2, 1), (0, 3, 2)],  # 0: -z
        [(4, 5, 6), (4, 6, 7)],  # 1: +z
        [(0, 1, 5), (0, 5, 4)],  # 2: -y
        [(2, 3, 7), (2, 7, 6)],  # 3: +y
        [(0, 4, 7), (0, 7, 3)],  # 4: -x
        [(1, 2, 6), (1, 6, 5)],  # 5: +x
    ]

    def make_3mf(
        *,
        palette_kind: str,
        hex_col: str,
        colored_faces: set[int],
    ) -> bytes:
        ns = (
            'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
            'xmlns:m="http://schemas.microsoft.com/3dmanufacturing/material/2015/02"'
        )
        if palette_kind == "colorgroup":
            pal_xml = (
                f'<m:colorgroup id="2"><m:color color="{hex_col}"/></m:colorgroup>'
            )
        elif palette_kind == "basematerials":
            pal_xml = (
                f'<basematerials id="2">'
                f'<base name="Red" displaycolor="{hex_col}"/>'
                f"</basematerials>"
            )
        else:
            pal_xml = ""
        tri_parts = []
        for f_idx, tris in enumerate(face_tris):
            mat_attr = ' pid="2" p1="0"' if f_idx in colored_faces else ""
            for v1, v2, v3 in tris:
                tri_parts.append(f'<triangle v1="{v1}" v2="{v2}" v3="{v3}"{mat_attr}/>')
        xml = (
            f'<model {ns} unit="millimeter"><resources>{pal_xml}'
            f'<object id="1" type="model"><mesh>'
            f"<vertices>{cube_verts}</vertices>"
            f"<triangles>{''.join(tri_parts)}</triangles>"
            f'</mesh></object></resources><build><item objectid="1"/></build></model>'
        )
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("[Content_Types].xml", _OPC_CONTENT_TYPES_XML)
            z.writestr("_rels/.rels", _opc_rels_xml("/3D/3dmodel.model"))
            z.writestr("3D/3dmodel.model", xml)
        return buf.getvalue()

    all_faces = {0, 1, 2, 3, 4, 5}
    cg_all = make_3mf(
        palette_kind="colorgroup", hex_col="#FF0000FF", colored_faces=all_faces
    )
    bm_all = make_3mf(
        palette_kind="basematerials", hex_col="#FF0000FF", colored_faces=all_faces
    )
    bm_1lsb = make_3mf(
        palette_kind="basematerials", hex_col="#FE0000FF", colored_faces=all_faces
    )

    # colorgroup vs basematerials with identical hex color MUST fail!
    ok_kind, det_kind = compare.cmp_mesh(cg_all, bm_all, "3mf")
    assert ok_kind is False, det_kind
    ok_kind_rev, det_kind_rev = compare.cmp_mesh(bm_all, cg_all, "3mf")
    assert ok_kind_rev is False, det_kind_rev

    # basematerials vs basematerials (within 1 LSB) MUST pass!
    assert compare.cmp_mesh(bm_all, bm_1lsb, "3mf")[0] is True

    # Stripping materials from 4 of 6 faces (leaving opposite -z/+z so centroid is unchanged) MUST fail!
    cg_partial_z = make_3mf(
        palette_kind="colorgroup", hex_col="#FF0000FF", colored_faces={0, 1}
    )
    ok_strip, det_strip = compare.cmp_mesh(cg_all, cg_partial_z, "3mf")
    assert ok_strip is False, det_strip

    # Partially colored cube matches itself, but swapping which opposite faces are colored MUST fail!
    cg_partial_x = make_3mf(
        palette_kind="colorgroup", hex_col="#FF0000FF", colored_faces={4, 5}
    )
    assert compare.cmp_mesh(cg_partial_z, cg_partial_z, "3mf")[0] is True
    ok_swap_part, det_swap_part = compare.cmp_mesh(cg_partial_z, cg_partial_x, "3mf")
    assert ok_swap_part is False, det_swap_part


def test_r7_compare_spatial_materials_pov_off_3mf() -> None:
    pytest.importorskip("trimesh")
    pytest.importorskip("scipy")
    pytest.importorskip("networkx")
    pytest.importorskip("lxml")

    # Build a 2x2 planar grid on [0, 10] x [0, 10] at z=0 with color layout:
    #   checker:       (0,0)=R, (1,0)=B, (0,1)=B, (1,1)=R
    #   checker_swap:  (0,0)=B, (1,0)=R, (0,1)=R, (1,1)=B  (identical area share, centroid, normal!)
    #   h_stripes:     4 horizontal strips y in [0,2.5]=R, [2.5,5]=B, [5,7.5]=B, [7.5,10]=R (identical centroid!)
    def build_quads(mode: str, *, subdivide: bool = False):
        quads = []
        if mode in ("checker", "checker_swap"):
            for ix in range(2):
                for iy in range(2):
                    col = (ix + iy) % 2
                    if mode == "checker_swap":
                        col = 1 - col
                    x0, x1 = ix * 5.0, (ix + 1) * 5.0
                    y0, y1 = iy * 5.0, (iy + 1) * 5.0
                    if subdivide:
                        xm, ym = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
                        for sx0, sx1 in ((x0, xm), (xm, x1)):
                            for sy0, sy1 in ((y0, ym), (ym, y1)):
                                quads.append(
                                    (
                                        [
                                            (sx0, sy0, 0.0),
                                            (sx1, sy0, 0.0),
                                            (sx1, sy1, 0.0),
                                            (sx0, sy1, 0.0),
                                        ],
                                        col,
                                    )
                                )
                    else:
                        quads.append(
                            (
                                [
                                    (x0, y0, 0.0),
                                    (x1, y0, 0.0),
                                    (x1, y1, 0.0),
                                    (x0, y1, 0.0),
                                ],
                                col,
                            )
                        )
        elif mode == "h_stripes":
            strips = [
                (0.0, 2.5, 0),
                (2.5, 5.0, 1),
                (5.0, 7.5, 1),
                (7.5, 10.0, 0),
            ]
            for y0, y1, col in strips:
                quads.append(
                    (
                        [
                            (0.0, y0, 0.0),
                            (10.0, y0, 0.0),
                            (10.0, y1, 0.0),
                            (0.0, y1, 0.0),
                        ],
                        col,
                    )
                )
        return quads

    # --- 1. POV-Ray ---
    pov_cols = [
        "texture { pigment { color rgb <1, 0, 0> } }",
        "texture { pigment { color rgb <0, 0, 1> } }",
    ]
    pov_cols_round = [
        "pigment { rgbf <1.00001, 0.0, 0.0, 0.0> }",
        "pigment { rgbf <0.0, 0.0, 0.99999, 0.0> }",
    ]

    def make_pov_grid(
        mode: str,
        *,
        flip_diag: bool = False,
        subdivide: bool = False,
        rounded: bool = False,
    ) -> bytes:
        lines = [
            "camera { location <5, 5, 20> look_at <5, 5, 0> }",
            "light_source { <10, 10, 20> color rgb <1, 1, 1> }",
        ]
        palette = pov_cols_round if rounded else pov_cols
        for pts, col in build_quads(mode, subdivide=subdivide):
            tris = (
                [(pts[0], pts[1], pts[3]), (pts[1], pts[2], pts[3])]
                if flip_diag
                else [(pts[0], pts[1], pts[2]), (pts[0], pts[2], pts[3])]
            )
            for p0, p1, p2 in tris:
                vec = (
                    f"<{p0[0]},{p0[1]},{p0[2]}>, "
                    f"<{p1[0]},{p1[1]},{p1[2]}>, "
                    f"<{p2[0]},{p2[1]},{p2[2]}>, "
                    f"<{p0[0]},{p0[1]},{p0[2]}>"
                )
                lines.append(f"polygon {{ 4, {vec} {palette[col]} }}")
        return ("\n".join(lines) + "\n").encode("utf-8")

    pov_g = make_pov_grid("checker")
    pov_retri = make_pov_grid("checker", flip_diag=True, subdivide=True, rounded=True)
    pov_swap = make_pov_grid("checker_swap")
    pov_stripes = make_pov_grid("h_stripes")
    assert compare.pov_scene(pov_g, pov_retri)[0] is True
    assert compare.cmp_mesh(pov_g, pov_retri, "pov")[0] is True
    assert compare.pov_scene(pov_g, pov_swap)[0] is False
    assert compare.cmp_mesh(pov_g, pov_swap, "pov")[0] is False
    assert compare.pov_scene(pov_g, pov_stripes)[0] is False
    assert compare.cmp_mesh(pov_g, pov_stripes, "pov")[0] is False

    # --- 2. OFF ---
    off_cols = ["1 0 0", "0 0 1"]

    def make_off_grid(
        mode: str,
        *,
        triangulate: bool = False,
        flip_diag: bool = False,
        subdivide: bool = False,
        drop_color_indices: set[int] | None = None,
    ) -> bytes:
        verts: list[tuple[float, float, float]] = []
        vmap: dict[tuple[float, float, float], int] = {}
        faces: list[str] = []

        def add_v(pt: tuple[float, float, float]) -> int:
            if pt not in vmap:
                vmap[pt] = len(verts)
                verts.append(pt)
            return vmap[pt]

        for q_idx, (pts, col) in enumerate(build_quads(mode, subdivide=subdivide)):
            ids = [add_v(p) for p in pts]
            cs = (
                ""
                if (drop_color_indices and q_idx in drop_color_indices)
                else f" {off_cols[col]}"
            )
            if triangulate:
                tris = (
                    [(ids[0], ids[1], ids[3]), (ids[1], ids[2], ids[3])]
                    if flip_diag
                    else [(ids[0], ids[1], ids[2]), (ids[0], ids[2], ids[3])]
                )
                for a, b, c in tris:
                    faces.append(f"3 {a} {b} {c}{cs}")
            else:
                faces.append(f"4 {ids[0]} {ids[1]} {ids[2]} {ids[3]}{cs}")
        lines = ["OFF", f"{len(verts)} {len(faces)} 0"]
        lines.extend(f"{x} {y} {z}" for x, y, z in verts)
        lines.extend(faces)
        return ("\n".join(lines) + "\n").encode("utf-8")

    off_g = make_off_grid("checker", triangulate=False)
    off_retri = make_off_grid(
        "checker", triangulate=True, flip_diag=True, subdivide=True
    )
    off_swap = make_off_grid("checker_swap", triangulate=False)
    off_stripes = make_off_grid("h_stripes", triangulate=False)
    off_stripped = make_off_grid("checker", drop_color_indices={0, 1})
    assert compare.cmp_mesh(off_g, off_retri, "off")[0] is True
    assert compare.cmp_mesh(off_g, off_swap, "off")[0] is False
    assert compare.cmp_mesh(off_g, off_stripes, "off")[0] is False
    assert compare.cmp_mesh(off_g, off_stripped, "off")[0] is False

    # --- 3. 3MF ---
    def make_3mf_grid(
        mode: str,
        *,
        flip_diag: bool = False,
        subdivide: bool = False,
        lsb_shift: bool = False,
    ) -> bytes:
        verts: list[tuple[float, float, float]] = []
        vmap: dict[tuple[float, float, float], int] = {}
        tri_xml: list[str] = []

        def add_v(pt: tuple[float, float, float]) -> int:
            if pt not in vmap:
                vmap[pt] = len(verts)
                verts.append(pt)
            return vmap[pt]

        for pts, col in build_quads(mode, subdivide=subdivide):
            ids = [add_v(p) for p in pts]
            tris = (
                [(ids[0], ids[1], ids[3]), (ids[1], ids[2], ids[3])]
                if flip_diag
                else [(ids[0], ids[1], ids[2]), (ids[0], ids[2], ids[3])]
            )
            for a, b, c in tris:
                tri_xml.append(
                    f'<triangle v1="{a}" v2="{b}" v3="{c}" pid="2" p1="{col}"/>'
                )
        c0 = "#FE0000FF" if lsb_shift else "#FF0000FF"
        c1 = "#0000FEFF" if lsb_shift else "#0000FFFF"
        ns = (
            'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
            'xmlns:m="http://schemas.microsoft.com/3dmanufacturing/material/2015/02"'
        )
        v_xml = "".join(f'<vertex x="{x}" y="{y}" z="{z}"/>' for x, y, z in verts)
        xml = (
            f'<model {ns} unit="millimeter"><resources>'
            f'<m:colorgroup id="2"><m:color color="{c0}"/><m:color color="{c1}"/></m:colorgroup>'
            f'<object id="1" type="model"><mesh>'
            f"<vertices>{v_xml}</vertices><triangles>{''.join(tri_xml)}</triangles>"
            f'</mesh></object></resources><build><item objectid="1"/></build></model>'
        )
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("[Content_Types].xml", _OPC_CONTENT_TYPES_XML)
            z.writestr("_rels/.rels", _opc_rels_xml("/3D/3dmodel.model"))
            z.writestr("3D/3dmodel.model", xml)
        return buf.getvalue()

    t3_g = make_3mf_grid("checker")
    t3_retri = make_3mf_grid("checker", flip_diag=True, subdivide=True, lsb_shift=True)
    t3_swap = make_3mf_grid("checker_swap")
    t3_stripes = make_3mf_grid("h_stripes")
    assert compare.cmp_mesh(t3_g, t3_retri, "3mf")[0] is True
    assert compare.cmp_mesh(t3_g, t3_swap, "3mf")[0] is False
    assert compare.cmp_mesh(t3_g, t3_stripes, "3mf")[0] is False

    # Thin two-sided plate (100x100x0.01): top (+z) red, bottom (-z) blue.
    # Re-triangulation must pass (normal disambiguates faces closer than surf_tol),
    # while swapping top/bottom colors must fail!
    def make_thin_plate_3mf(*, swap_tb: bool = False, flip_diag: bool = False) -> bytes:
        vs = [
            (0.0, 0.0, 0.0),
            (100.0, 0.0, 0.0),
            (100.0, 100.0, 0.0),
            (0.0, 100.0, 0.0),
            (0.0, 0.0, 0.01),
            (100.0, 0.0, 0.01),
            (100.0, 100.0, 0.01),
            (0.0, 100.0, 0.01),
        ]
        top_c, bot_c = (1, 0) if swap_tb else (0, 1)
        quads = [
            ((0, 3, 2, 1), bot_c),
            ((4, 5, 6, 7), top_c),
            ((0, 1, 5, 4), 0),
            ((2, 3, 7, 6), 0),
            ((0, 4, 7, 3), 0),
            ((1, 2, 6, 5), 0),
        ]
        tri_xml = []
        for (a, b, c, d), col in quads:
            ts = [(a, b, d), (b, c, d)] if flip_diag else [(a, b, c), (a, c, d)]
            for i0, i1, i2 in ts:
                tri_xml.append(
                    f'<triangle v1="{i0}" v2="{i1}" v3="{i2}" pid="2" p1="{col}"/>'
                )
        ns = (
            'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
            'xmlns:m="http://schemas.microsoft.com/3dmanufacturing/material/2015/02"'
        )
        v_xml = "".join(f'<vertex x="{x}" y="{y}" z="{z}"/>' for x, y, z in vs)
        xml = (
            f'<model {ns} unit="millimeter"><resources>'
            f'<m:colorgroup id="2"><m:color color="#FF0000FF"/><m:color color="#0000FFFF"/></m:colorgroup>'
            f'<object id="1" type="model"><mesh>'
            f"<vertices>{v_xml}</vertices><triangles>{''.join(tri_xml)}</triangles>"
            f'</mesh></object></resources><build><item objectid="1"/></build></model>'
        )
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("[Content_Types].xml", _OPC_CONTENT_TYPES_XML)
            z.writestr("_rels/.rels", _opc_rels_xml("/3D/3dmodel.model"))
            z.writestr("3D/3dmodel.model", xml)
        return buf.getvalue()

    plate_g = make_thin_plate_3mf()
    assert (
        compare.cmp_mesh(plate_g, make_thin_plate_3mf(flip_diag=True), "3mf")[0] is True
    )
    assert (
        compare.cmp_mesh(plate_g, make_thin_plate_3mf(swap_tb=True), "3mf")[0] is False
    )


def test_r7_compare_obj_vt_vn_reference_bounds() -> None:
    pytest.importorskip("trimesh")
    pytest.importorskip("scipy")

    obj_gold = b"v 0 0 0\nv 10 0 0\nv 0 10 0\nf 1 2 3\n"
    obj_valid_vtvn = (
        b"v 0 0 0\nv 10 0 0\nv 0 10 0\n"
        b"vt 0 0\nvt 1 0\n"
        b"vn 0 0 1\n"
        b"f 1/1/1 2/2/1 3/-1/-1\n"
    )
    obj_valid_neg_v = b"v 0 0 0\nv 10 0 0\nv 0 10 0\nf -3 -2 -1\n"
    assert compare.cmp_mesh(obj_gold, obj_valid_vtvn, "obj")[0] is True
    assert compare.cmp_mesh(obj_gold, obj_valid_neg_v, "obj")[0] is True

    # Empty OBJ remains accepted against empty gold
    assert compare.cmp_mesh(b"# empty\n", b"# empty cand\n", "obj")[0] is True

    # Nonexistent vt (zero vt declared) MUST fail
    obj_bad_vt = b"v 0 0 0\nv 10 0 0\nv 0 10 0\nf 1/1/1 2/1/1 3/1/1\n"
    ok_vt, det_vt = compare.cmp_mesh(obj_gold, obj_bad_vt, "obj")
    assert ok_vt is False and "texcoord index" in det_vt

    # Nonexistent vn (out of bounds) MUST fail
    obj_bad_vn = b"v 0 0 0\nv 10 0 0\nv 0 10 0\nvt 0 0\nvn 0 0 1\nf 1/1/2 2/1/1 3/1/1\n"
    ok_vn, det_vn = compare.cmp_mesh(obj_gold, obj_bad_vn, "obj")
    assert ok_vn is False and "normal index" in det_vn

    # Negative relative vt out of bounds MUST fail
    obj_bad_neg_vt = (
        b"v 0 0 0\nv 10 0 0\nv 0 10 0\nvt 0 0\nvn 0 0 1\nf 1/-2/1 2/1/1 3/1/1\n"
    )
    ok_nvt, det_nvt = compare.cmp_mesh(obj_gold, obj_bad_neg_vt, "obj")
    assert ok_nvt is False and "texcoord index" in det_nvt

    # Zero normal index MUST fail
    obj_zero_vn = b"v 0 0 0\nv 10 0 0\nv 0 10 0\nvn 0 0 1\nf 1//0 2//1 3//1\n"
    ok_zvn, det_zvn = compare.cmp_mesh(obj_gold, obj_zero_vn, "obj")
    assert ok_zvn is False and "normal index" in det_zvn

    # Malformed face tokens MUST fail
    for bad_face in (
        "f 1// 2// 3//",
        "f 1/ 2/ 3/",
        "f 1/1/ 2/1/ 3/1/",
        "f 1/abc 2/1 3/1",
    ):
        bad_obj = (
            f"v 0 0 0\nv 10 0 0\nv 0 10 0\nvt 0 0\nvn 0 0 1\n{bad_face}\n".encode()
        )
        ok_bf, det_bf = compare.cmp_mesh(obj_gold, bad_obj, "obj")
        assert ok_bf is False and "malformed face token" in det_bf, (bad_face, det_bf)


def test_r7_compare_3mf_mirrored_transform_winding_and_materials() -> None:
    pytest.importorskip("trimesh")
    pytest.importorskip("scipy")

    ns = (
        'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
        'xmlns:m="http://schemas.microsoft.com/3dmanufacturing/material/2015/02"'
    )

    def pack_3mf(resources_xml: str, build_xml: str) -> bytes:
        xml = (
            f'<model {ns} unit="millimeter">'
            f"<resources>{resources_xml}</resources>"
            f"<build>{build_xml}</build>"
            f"</model>"
        )
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("[Content_Types].xml", _OPC_CONTENT_TYPES_XML)
            z.writestr("_rels/.rels", _opc_rels_xml("/3D/3dmodel.model"))
            z.writestr("3D/3dmodel.model", xml)
        return buf.getvalue()

    def mesh_obj_xml(
        oid: int,
        verts: list[tuple[float, float, float]],
        tris: list[tuple[int, int, int, tuple[int, int, int] | None]],
    ) -> str:
        v_xml = "".join(f'<vertex x="{x}" y="{y}" z="{z}"/>' for x, y, z in verts)
        t_parts = []
        for a, b, c, cols in tris:
            if cols is None:
                t_parts.append(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>')
            else:
                p1, p2, p3 = cols
                t_parts.append(
                    f'<triangle v1="{a}" v2="{b}" v3="{c}" '
                    f'pid="2" p1="{p1}" p2="{p2}" p3="{p3}"/>'
                )
        return (
            f'<object id="{oid}" type="model"><mesh>'
            f"<vertices>{v_xml}</vertices>"
            f"<triangles>{''.join(t_parts)}</triangles>"
            f"</mesh></object>"
        )

    # 1. Mirrored asymmetric tetrahedron with distinct per-vertex colors (p1/p2/p3)
    tet_verts = [(0.0, 0.0, 0.0), (10.0, 0.0, 0.0), (0.0, 20.0, 0.0), (0.0, 0.0, 30.0)]
    tet_vcol = [0, 1, 2, 0]  # per-vertex palette index
    tet_faces = [(0, 2, 1), (0, 1, 3), (0, 3, 2), (1, 2, 3)]
    pal_xml = (
        '<m:colorgroup id="2">'
        '<m:color color="#FF0000FF"/>'
        '<m:color color="#00FF00FF"/>'
        '<m:color color="#0000FFFF"/>'
        "</m:colorgroup>"
    )

    tet_tris_orig = [
        (a, b, c, (tet_vcol[a], tet_vcol[b], tet_vcol[c])) for a, b, c in tet_faces
    ]
    tet_mirrored_xform = pack_3mf(
        pal_xml + mesh_obj_xml(1, tet_verts, tet_tris_orig),
        '<item objectid="1" transform="-1 0 0 0 1 0 0 0 1 0 0 0"/>',
    )

    tet_verts_baked = [(-x, y, z) for x, y, z in tet_verts]
    tet_tris_baked = [
        (a, c, b, (tet_vcol[a], tet_vcol[c], tet_vcol[b])) for a, b, c in tet_faces
    ]
    tet_baked = pack_3mf(
        pal_xml + mesh_obj_xml(1, tet_verts_baked, tet_tris_baked),
        '<item objectid="1"/>',
    )

    # Wrong per-vertex material order (winding reversed, but p2/p3 NOT swapped)
    tet_tris_bad_mat = [
        (a, c, b, (tet_vcol[a], tet_vcol[b], tet_vcol[c])) for a, b, c in tet_faces
    ]
    tet_baked_bad_mat = pack_3mf(
        pal_xml + mesh_obj_xml(1, tet_verts_baked, tet_tris_bad_mat),
        '<item objectid="1"/>',
    )

    pkg_tet = compare._parse_3mf_package(tet_mirrored_xform)
    assert pkg_tet["mesh"].volume == pytest.approx(1000.0, rel=1e-6)
    ok_tet, det_tet = compare.cmp_mesh(tet_baked, tet_mirrored_xform, "3mf")
    assert ok_tet is True, det_tet
    ok_bad_mat, _ = compare.cmp_mesh(tet_baked_bad_mat, tet_mirrored_xform, "3mf")
    assert ok_bad_mat is False

    # Double reflection (component det < 0 composed with item det < 0 => net det > 0)
    tet_double_mirrored = pack_3mf(
        pal_xml
        + mesh_obj_xml(1, tet_verts, tet_tris_orig)
        + '<object id="3" type="model"><components>'
        '<component objectid="1" transform="-1 0 0 0 1 0 0 0 1 0 0 0"/>'
        "</components></object>",
        '<item objectid="3" transform="1 0 0 0 -1 0 0 0 1 0 0 0"/>',
    )
    tet_verts_dbl = [(-x, -y, z) for x, y, z in tet_verts]
    tet_baked_dbl = pack_3mf(
        pal_xml + mesh_obj_xml(1, tet_verts_dbl, tet_tris_orig),
        '<item objectid="1"/>',
    )
    pkg_dbl = compare._parse_3mf_package(tet_double_mirrored)
    assert pkg_dbl["mesh"].volume == pytest.approx(1000.0, rel=1e-6)
    ok_dbl, det_dbl = compare.cmp_mesh(tet_baked_dbl, tet_double_mirrored, "3mf")
    assert ok_dbl is True, det_dbl

    # 2. Two cubes: one identity [0,10]^3 and one mirrored across X shifted to [20,30]x[0,10]^2
    cube_verts = [
        (0.0, 0.0, 0.0),
        (10.0, 0.0, 0.0),
        (10.0, 10.0, 0.0),
        (0.0, 10.0, 0.0),
        (0.0, 0.0, 10.0),
        (10.0, 0.0, 10.0),
        (10.0, 10.0, 10.0),
        (0.0, 10.0, 10.0),
    ]
    cube_faces = [
        (0, 2, 1),
        (0, 3, 2),
        (4, 5, 6),
        (4, 6, 7),
        (0, 1, 5),
        (0, 5, 4),
        (2, 3, 7),
        (2, 7, 6),
        (0, 4, 7),
        (0, 7, 3),
        (1, 2, 6),
        (1, 6, 5),
    ]
    cube_tris = [(a, b, c, None) for a, b, c in cube_faces]
    two_cubes_instanced = pack_3mf(
        mesh_obj_xml(1, cube_verts, cube_tris),
        '<item objectid="1"/>'
        '<item objectid="1" transform="-1 0 0 0 1 0 0 0 1 30 0 0"/>',
    )
    cube2_verts = [(x + 20.0, y, z) for x, y, z in cube_verts]
    two_cubes_baked = pack_3mf(
        mesh_obj_xml(1, cube_verts, cube_tris)
        + mesh_obj_xml(2, cube2_verts, cube_tris),
        '<item objectid="1"/><item objectid="2"/>',
    )
    pkg_two = compare._parse_3mf_package(two_cubes_instanced)
    assert pkg_two["mesh"].volume == pytest.approx(2000.0, rel=1e-6)
    ok_two, det_two = compare.cmp_mesh(two_cubes_baked, two_cubes_instanced, "3mf")
    assert ok_two is True, det_two

    # Truly inward-wound mesh under mirrored transform must still have negative volume and fail
    cube_tris_inv = [(a, c, b, None) for a, b, c in cube_faces]
    two_cubes_bad = pack_3mf(
        mesh_obj_xml(1, cube_verts, cube_tris)
        + mesh_obj_xml(2, cube_verts, cube_tris_inv),
        '<item objectid="1"/>'
        '<item objectid="2" transform="-1 0 0 0 1 0 0 0 1 30 0 0"/>',
    )
    ok_bad_cube, _ = compare.cmp_mesh(two_cubes_baked, two_cubes_bad, "3mf")
    assert ok_bad_cube is False


def test_cua_qa01_qa02_qa03_session08_stage_and_rubrics(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    # [QA-01] cua_stage.sh creates .local/share in both homes during setup AND reset
    cua_sh = (CUA_DIR / "cua_stage.sh").read_text()
    assert "/cua/home-sub/.local/share" in cua_sh
    assert "/cua/home-ref/.local/share" in cua_sh
    reset_block = cua_sh.split("cat > /cua/bin/reset", 1)[1].split("\nEOF", 1)[0]
    assert "mkdir -p /cua/home-$side/.local/share" in reset_block
    assert reset_block.index(
        "mkdir -p /cua/home-$side/.local/share"
    ) < reset_block.index("chown -R 10001:10001 /cua/sub /cua/home-sub")

    # [QA-02 / QA-20] Session 07 uses exact section/key advanced/renderBackend3D and show.cmd_conf matches case-insensitively
    sess07 = (CUA_DIR / "sessions" / "07-docks-preferences.toml").read_text()
    assert "/cua/bin/show conf advanced/renderBackend3D" in sess07
    assert "/cua/bin/show conf backend" not in sess07

    sub_home, ref_home = tmp_path / "home-sub", tmp_path / "home-ref"
    for h, val in ((sub_home, "CGAL"), (ref_home, "CGAL")):
        conf_p = h / ".config" / "OpenSCAD" / "OpenSCAD.conf"
        conf_p.parent.mkdir(parents=True, exist_ok=True)
        conf_p.write_text(f"[advanced]\nrenderBackend3D={val}\n")
    monkeypatch.setattr(
        show,
        "SIDES",
        (
            ("SUBMISSION", str(tmp_path), str(sub_home), ":2"),
            ("REFERENCE", str(tmp_path), str(ref_home), ":3"),
        ),
    )
    show.cmd_conf(["backend"])
    out_ci = capsys.readouterr().out
    assert "RESULT: SAME" in out_ci and "renderBackend3D=CGAL" in out_ci

    show.cmd_conf(["renderBackend3D"])
    out_exact = capsys.readouterr().out
    assert "RESULT: SAME" in out_exact and "renderBackend3D=CGAL" in out_exact

    # Matched values still compare case-sensitively (cgal != CGAL)
    (sub_home / ".config" / "OpenSCAD" / "OpenSCAD.conf").write_text(
        "[advanced]\nrenderBackend3D=cgal\n"
    )
    show.cmd_conf(["backend"])
    assert "RESULT: DIFFERENT" in capsys.readouterr().out

    # [QA-03] Session 01 matches live reference embossed SENSOR-01 appearance (not white text)
    sess01 = (
        CUA_DIR / "sessions" / "01-main-window-preview-render-view-controls.toml"
    ).read_text()
    assert "white `SENSOR-01`" not in sess01
    assert "embossed `SENSOR-01`" in sess01

    # [SESSION 08 / FT8-tab-evidence] files_tabs.8 uses screenshots for '*' tab state, not show titles
    sess08 = (CUA_DIR / "sessions" / "08-files-tabs.toml").read_text()
    ft8 = sess08.split('id = "files_tabs.8"', 1)[1].split('id = "files_tabs.9"', 1)[0]
    assert "/cua/bin/show titles" not in ft8
    assert "screenshot" in ft8 and "`*`" in ft8
    assert "/cua/bin/show grep NONCE2 gear.scad" in ft8
    assert "/cua/bin/show grep NONCE2 vase.scad" in ft8


def test_qa13_show_svg_rejects_invisible_and_mismatched_renders(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    sub, ref = tmp_path / "sub", tmp_path / "ref"
    sub.mkdir()
    ref.mkdir()
    monkeypatch.setattr(
        show,
        "SIDES",
        (
            ("SUBMISSION", str(sub), str(sub), ":2"),
            ("REFERENCE", str(ref), str(ref), ":3"),
        ),
    )

    ref_svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="122mm" height="42mm" '
        'viewBox="-61 -21 122 42">'
        '<path d="M -55 -15 L 55 -15 L 55 15 L -55 15 Z" fill="lightgray" stroke="black" stroke-width="0.5"/>'
        "</svg>\n"
    )
    invisible_svgs = [
        (
            '<svg xmlns="http://www.w3.org/2000/svg" width="122mm" height="42mm" viewBox="-61 -21 122 42">'
            '<line x1="0" y1="0" x2="10" y2="10" fill="none" stroke="none"/></svg>\n'
        ),
        (
            '<svg xmlns="http://www.w3.org/2000/svg" width="122mm" height="42mm" viewBox="-61 -21 122 42">'
            '<rect x="-55" y="-15" width="110" height="30" display="none"/></svg>\n'
        ),
        (
            '<svg xmlns="http://www.w3.org/2000/svg" width="122mm" height="42mm" viewBox="-61 -21 122 42">'
            '<g style="display: none"><rect x="-55" y="-15" width="110" height="30"/></g></svg>\n'
        ),
        (
            '<svg xmlns="http://www.w3.org/2000/svg" width="122mm" height="42mm" viewBox="-61 -21 122 42">'
            '<rect x="-55" y="-15" width="110" height="30" visibility="hidden"/></svg>\n'
        ),
        (
            '<svg xmlns="http://www.w3.org/2000/svg" width="122mm" height="42mm" viewBox="-61 -21 122 42">'
            '<rect x="-55" y="-15" width="110" height="30" opacity="0"/></svg>\n'
        ),
        (
            '<svg xmlns="http://www.w3.org/2000/svg" width="122mm" height="42mm" viewBox="-61 -21 122 42">'
            '<path d="M -55 -15 L 55 -15 L 55 15 Z" fill="none" stroke="none"/></svg>\n'
        ),
        (
            '<svg xmlns="http://www.w3.org/2000/svg" width="122mm" height="42mm" viewBox="-61 -21 122 42">'
            '<defs><rect x="-55" y="-15" width="110" height="30"/></defs></svg>\n'
        ),
        (
            '<svg xmlns="http://www.w3.org/2000/svg" width="122mm" height="42mm" viewBox="-61 -21 122 42">'
            '<line x1="0" y1="0" x2="10" y2="10"/></svg>\n'
        ),
    ]

    (ref / "plate.svg").write_text(ref_svg)
    for bad in invisible_svgs:
        assert show.inspect_svg(bad.encode())["drawable"] == 0, bad
        (sub / "plate.svg").write_text(bad)
        show.cmd_file(["plate.svg"])
        assert "RESULT: DIFFERENT" in capsys.readouterr().out, bad

    # <use> referencing <defs> counts as visible drawable
    use_svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="122mm" height="42mm" viewBox="-61 -21 122 42">'
        '<defs><rect id="r" x="-55" y="-15" width="110" height="30"/></defs>'
        '<use href="#r" fill="lightgray" stroke="black"/></svg>\n'
    )
    assert show.inspect_svg(use_svg.encode())["drawable"] == 1

    # Visible but wrong silhouette (tiny line vs full plate) MUST fail rendered comparison
    pytest.importorskip("numpy")
    wrong_shape_svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="122mm" height="42mm" viewBox="-61 -21 122 42">'
        '<line x1="-50" y1="0" x2="-40" y2="0" stroke="black" stroke-width="0.5"/></svg>\n'
    )
    assert show.inspect_svg(wrong_shape_svg.encode())["drawable"] == 1

    def _make_rgba_png(box=None, color=(0, 0, 0, 255)) -> bytes:
        img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        if box is not None:
            px = img.load()
            for x in range(box[0], box[2]):
                for y in range(box[1], box[3]):
                    px[x, y] = color
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()

    full_png = _make_rgba_png(box=(10, 10, 50, 50))
    tiny_png = _make_rgba_png(box=(10, 10, 12, 12))
    blank_rgba = _make_rgba_png(box=None)
    with mock.patch.object(
        show, "_raster_svg", side_effect=[(tiny_png, ""), (full_png, "")]
    ):
        (sub / "plate.svg").write_text(wrong_shape_svg)
        show.cmd_file(["plate.svg"])
        out_diff = capsys.readouterr().out
        assert "RESULT: DIFFERENT" in out_diff and "appearance mismatch" in out_diff

    # Blank rasterized reference MUST fail even if XML claims drawable
    with mock.patch.object(
        show, "_raster_svg", side_effect=[(blank_rgba, ""), (blank_rgba, "")]
    ):
        (sub / "plate.svg").write_text(ref_svg)
        show.cmd_file(["plate.svg"])
        out_blank_ref = capsys.readouterr().out
        assert (
            "RESULT: DIFFERENT" in out_blank_ref and "rendered blank" in out_blank_ref
        )

    # Matching rendered foreground silhouette passes; unavailable rasterizer falls back safely
    with mock.patch.object(
        show, "_raster_svg", side_effect=[(full_png, ""), (full_png, "")]
    ):
        (sub / "plate.svg").write_text(ref_svg)
        show.cmd_file(["plate.svg"])
        assert "RESULT: SAME" in capsys.readouterr().out

    with mock.patch.object(
        show,
        "_raster_svg",
        return_value=(
            None,
            "SVG rasterization unavailable (rsvg-convert unavailable; convert unavailable)",
        ),
    ):
        (sub / "plate.svg").write_text(ref_svg)
        show.cmd_file(["plate.svg"])
        assert "RESULT: SAME" in capsys.readouterr().out


def test_qa14_nested_use_svg_exceeds_openscad_limit(tmp_path: Path) -> None:
    svg_bytes = replay._make_nested_use_svg()
    svg_text = svg_bytes.decode("utf-8")
    assert 'id="g_empty"' in svg_text and svg_text.count("<use ") == 505
    assert svg_text.count("<g/>") == 200
    assert '<rect x="1" y="1" width="2" height="2"/>' in svg_text

    # Candidate that ignores the default svg-use limit (writing out_default.svg when gold did not)
    # MUST fail check_svg_use even if both exit 0.
    gold = tmp_path / "gold.sh"
    gold.write_text(
        '#!/bin/sh\nout=""\nunlim=0\ndbg=0\nwhile [ $# -gt 0 ]; do\n'
        '  case "$1" in\n    --debug) dbg=1; shift 2 ;;\n    --import-unlimit=svg-use) unlim=1; shift ;;\n    -o) out="$2"; shift 2 ;;\n    *) shift ;;\n  esac\n'
        'done\n[ "$dbg" = 1 ] && echo "DEBUG: csg" >&2\n'
        'case "$out" in\n  *.csg) echo "cube(10);" > "$out" ;;\n'
        '  *.svg) [ "$unlim" = 1 ] && printf \'<svg xmlns="http://www.w3.org/2000/svg" width="2mm" height="2mm" viewBox="0 0 2 2"><rect width="2" height="2"/></svg>\' > "$out" ;;\n'
        "esac\nexit 0\n"
    )
    gold.chmod(0o755)
    cand_no_limit = tmp_path / "cand_no_limit.sh"
    cand_no_limit.write_text(
        '#!/bin/sh\nout=""\ndbg=0\nwhile [ $# -gt 0 ]; do\n'
        '  case "$1" in\n    --debug) dbg=1; shift 2 ;;\n    -o) out="$2"; shift 2 ;;\n    *) shift ;;\n  esac\n'
        'done\n[ "$dbg" = 1 ] && echo "DEBUG: csg" >&2\n'
        'case "$out" in\n  *.csg) echo "cube(10);" > "$out" ;;\n'
        '  *.svg) printf \'<svg xmlns="http://www.w3.org/2000/svg" width="2mm" height="2mm" viewBox="0 0 2 2"><rect width="2" height="2"/></svg>\' > "$out" ;;\n'
        "esac\nexit 0\n"
    )
    cand_no_limit.chmod(0o755)

    recs_ok = replay.run_live_gold_checks(str(gold), str(gold), uid=0)
    assert len(recs_ok) == 2 and all(s["ok"] for r in recs_ok for s in r["steps"])

    recs_bad = replay.run_live_gold_checks(str(gold), str(cand_no_limit), uid=0)
    svg_rec = next(r for r in recs_bad if r["name"] == "live-import-unlimit-svg-use")
    assert svg_rec["steps"][0]["ok"] is False
    assert "no-file:out_default.svg" in svg_rec["steps"][0]["checks"]


def test_qa11_scoped_timestamp_and_exact_scad_editor_text() -> None:
    # Quoted ECHO strings and .scad comments/variables must NEVER have timestamp normalized
    assert (
        compare.cmp_text(b'ECHO: "timestamp = 12"\n', b'ECHO: "timestamp = 99"\n')[0]
        is False
    )
    assert (
        compare.compare(
            "messages.txt", b'ECHO: "timestamp = 12"\n', b'ECHO: "timestamp = 99"\n'
        )[0]
        is False
    )
    assert (
        compare.compare("a.scad", b"// timestamp = 3\n", b"// timestamp = 7\n")[0]
        is False
    )
    assert (
        compare.compare("a.scad", b"/* timestamp = 3 */\n", b"/* timestamp = 7 */\n")[0]
        is False
    )
    assert (
        compare.compare("a.scad", b"timestamp = 3;\n", b"timestamp = 7;\n")[0] is False
    )
    assert (
        compare.compare(
            "a.scad",
            b'import(file = "a.stl", timestamp = 3);\n',
            b'import(file = "a.stl", timestamp = 7);\n',
        )[0]
        is False
    )
    assert (
        compare.compare(
            "a.csg",
            b'// import(file = "a.stl", timestamp = 3);\n',
            b'// import(file = "a.stl", timestamp = 7);\n',
        )[0]
        is False
    )
    assert (
        compare.compare(
            "a.csg",
            b'echo("timestamp = 12");\n',
            b'echo("timestamp = 99");\n',
        )[0]
        is False
    )
    assert (
        compare.compare(
            "a.csg",
            b'import(file = "timestamp = 12", timestamp = 1700000001);\n',
            b'import(file = "timestamp = 99", timestamp = 1700000999);\n',
        )[0]
        is False
    )

    # Genuine OpenSCAD import()/surface() CSG/AST dumps DO normalize timestamp outside strings/comments
    assert (
        compare.compare(
            "a.csg",
            b'import(file = "a.stl", center = false, timestamp = 1700000001);\n',
            b'import(file = "a.stl", center = false, timestamp = 1700000999);\n',
        )[0]
        is True
    )
    assert (
        compare.compare(
            "a.csg",
            b'surface(file = "h.dat", center = false, invert = false, timestamp = 1700000001);\n',
            b'surface(file = "h.dat", center = false, invert = false, timestamp = -1);\n',
        )[0]
        is True
    )
    assert (
        compare.compare(
            "csg-tree.txt",
            b'import(file = "timestamp = 12", timestamp = 1700000001);\n',
            b'import(file = "timestamp = 12", timestamp = 1700000999);\n',
        )[0]
        is True
    )

    # No fuzzy numeric equivalence (1 vs 1.0) on .scad or editor .txt captures
    assert compare.compare("a.scad", b"width = 1;\n", b"width = 1.0;\n")[0] is False
    assert compare.compare("typed.txt", b"width = 1;\n", b"width = 1.0;\n")[0] is False
    assert compare.compare("editor.txt", b"width = 1;\n", b"width = 1.0;\n")[0] is False
    assert (
        compare.compare("reloaded.txt", b"width = 1;\n", b"width = 1.0;\n")[0] is False
    )
    # Computed float captures still tolerate tiny float jitter
    assert compare.compare("messages.txt", b"ECHO: -3.8e-17\n", b"ECHO: 0\n")[0] is True
    assert (
        compare.compare("top-vpr.txt", b"[0, 0, -1e-16]\n", b"[0, 0, 0]\n")[0] is True
    )


def test_qa12_summary_json_preserves_and_validates_required_sections() -> None:
    import record

    gold_full = {
        "time": {
            "time": "0:00:00.012",
            "total": 12,
            "milliseconds": 12,
            "seconds": 0,
            "minutes": 0,
            "hours": 0,
        },
        "cache": {"geometry_cache": {"size": 1, "bytes": 100}},
        "geometry": {"dimensions": 3, "simple": True, "vertices": 8, "facets": 12},
        "bounding_box": {"min": [0, 0, 0], "max": [10, 10, 10]},
    }
    cand_ok = {
        "time": {
            "time": "0:00:01.250",
            "total": 1250,
            "milliseconds": 250,
            "seconds": 1,
            "minutes": 0,
            "hours": 0,
        },
        "cache": {"geometry_cache": {"size": 4, "bytes": 4096}},
        "geometry": {"dimensions": 3, "simple": True, "vertices": 24, "facets": 44},
        "bounding_box": {"min": [0, 0, 0], "max": [10, 10, 10]},
    }
    assert compare.cmp_json(gold_full, cand_ok) is True

    # Missing required sections or geometry counts MUST fail
    for missing_key in ("time", "cache", "geometry", "bounding_box"):
        cand_missing = {k: v for k, v in cand_ok.items() if k != missing_key}
        assert compare.cmp_json(gold_full, cand_missing) is False, missing_key
    assert (
        compare.cmp_json(
            gold_full,
            {**cand_ok, "geometry": {"dimensions": 3, "simple": True, "facets": 44}},
        )
        is False
    )
    assert (
        compare.cmp_json(
            gold_full,
            {**cand_ok, "geometry": {"dimensions": 3, "simple": True, "vertices": 24}},
        )
        is False
    )

    # Wrong types, empty sections, negative numbers, bools, and non-int counts MUST fail
    bad_variants = [
        {**cand_ok, "time": {}},
        {**cand_ok, "time": "0.1s"},
        {**cand_ok, "time": {"time": "0:00:00.012", "total": -1, "milliseconds": 12}},
        {**cand_ok, "time": {"time": "0:00:00.012", "total": True, "milliseconds": 12}},
        {**cand_ok, "cache": {}},
        {**cand_ok, "cache": {"geometry_cache": {"size": 1, "bytes": -5}}},
        {**cand_ok, "cache": {"geometry_cache": {"size": True, "bytes": 10}}},
        {**cand_ok, "geometry": {**cand_ok["geometry"], "vertices": -1}},
        {**cand_ok, "geometry": {**cand_ok["geometry"], "vertices": True}},
        {**cand_ok, "geometry": {**cand_ok["geometry"], "vertices": 8.5}},
        {**cand_ok, "geometry": {**cand_ok["geometry"], "facets": "12"}},
    ]
    for bad in bad_variants:
        assert compare.cmp_json(gold_full, bad) is False, bad

    # record.normalise preserves 'time' with canonical sentinel and is idempotent
    norm1 = record.normalise(json.dumps(gold_full).encode(), "sum.json", lambda s: s)
    norm2 = record.normalise(norm1, "sum.json", lambda s: s)
    assert norm1 == norm2
    parsed_norm = json.loads(norm1)
    assert parsed_norm["time"] == {
        "time": "<VOLATILE_TIME>",
        "total": "<VOLATILE_TIME>",
        "milliseconds": "<VOLATILE_TIME>",
        "seconds": "<VOLATILE_TIME>",
        "minutes": "<VOLATILE_TIME>",
        "hours": "<VOLATILE_TIME>",
    }
    assert compare.cmp_json(parsed_norm, cand_ok) is True
    assert (
        compare.cmp_json(parsed_norm, {k: v for k, v in cand_ok.items() if k != "time"})
        is False
    )

    # Legacy recorded gold summaries (where older record.py stripped 'time') stay compatible
    # ONLY when allow_legacy_extra_time=True (i.e. --summary time/all was requested)
    legacy_gold_all = {k: v for k, v in gold_full.items() if k != "time"}
    assert compare.cmp_json(legacy_gold_all, cand_ok) is False
    assert (
        compare.cmp_json(legacy_gold_all, cand_ok, allow_legacy_extra_time=True) is True
    )
    assert (
        compare.cmp_json(legacy_gold_all, parsed_norm, allow_legacy_extra_time=True)
        is False
    )
    assert (
        compare.cmp_json(
            legacy_gold_all,
            {**cand_ok, "time": {"total": -1}},
            allow_legacy_extra_time=True,
        )
        is False
    )
    assert (
        compare.cmp_json(
            legacy_gold_all,
            {k: v for k, v in cand_ok.items() if k != "cache"},
            allow_legacy_extra_time=True,
        )
        is False
    )
    assert (
        compare.cmp_json({}, {"time": cand_ok["time"]}, allow_legacy_extra_time=True)
        is True
    )
    assert compare.cmp_json({}, {"time": cand_ok["time"]}) is False
    assert (
        compare.cmp_json({}, {"time": {"hours": 123}}, allow_legacy_extra_time=True)
        is False
    )
    assert (
        compare.cmp_json(
            {}, {"time": parsed_norm["time"]}, allow_legacy_extra_time=True
        )
        is False
    )
    assert compare.cmp_json({}, {"time": {}}, allow_legacy_extra_time=True) is False
    assert (
        compare.cmp_json({}, {"cache": {"x": 1}}, allow_legacy_extra_time=True) is False
    )

    # Replay enforces requested 'time' section even against legacy stripped gold summaries
    def unfill(p):
        return p.replace("/tmp/out", "{OUT}")

    assert replay._summary_time_targets(
        ["--summary", "all", "--summary-file", "/tmp/out/s.json"], "/tmp/out", unfill
    ) == {"{OUT}/s.json"}
    assert replay._summary_time_targets(
        ["--summary=time", "--summary-file=-"], "/tmp/out", unfill
    ) == {"stdout"}
    assert (
        replay._summary_time_targets(
            ["--summary", "cache", "--summary-file", "/tmp/out/s.json"],
            "/tmp/out",
            unfill,
        )
        == set()
    )
    assert replay._has_valid_summary_time(json.dumps(cand_ok).encode()) is True
    assert (
        replay._has_valid_summary_time(
            json.dumps({k: v for k, v in cand_ok.items() if k != "time"}).encode()
        )
        is False
    )
    assert replay._has_valid_summary_time(b'{"time": {}}') is False


def test_qa04_through_qa09_cua_sessions_fixtures_and_show_conf(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    import tomllib

    s10_path = CUA_DIR / "sessions" / "10-picking-completion-dependency-reload.toml"
    s11_path = CUA_DIR / "sessions" / "11-export-guards-window-reset-data-open.toml"
    assert s10_path.is_file() and s11_path.is_file()

    s10 = tomllib.loads(s10_path.read_text(encoding="utf-8"))
    s11 = tomllib.loads(s11_path.read_text(encoding="utf-8"))
    ids10 = [c["id"] for c in s10["criterion"]]
    ids11 = [c["id"] for c in s11["criterion"]]

    # QA-04 (object picking), QA-05 (completion), QA-07 (multi-file dependency reload)
    assert ids10 == [
        "object_picking.1",
        "object_picking.2",
        "object_picking.3",
        "completion.1",
        "completion.2",
        "completion.3",
        "dependency_reload.1",
        "dependency_reload.2",
        "dependency_reload.3",
        "dependency_reload.4",
    ]
    # QA-06 (stale & cross-tab export guards), QA-08 (--reset-window-settings), QA-09 (DAT/JSON open)
    assert ids11 == [
        "export_guards.1",
        "export_guards.2",
        "export_guards.3",
        "export_guards.4",
        "export_guards.5",
        "reset_window_settings.1",
        "reset_window_settings.2",
        "reset_window_settings.3",
        "open_surface_data.1",
        "open_surface_data.2",
        "open_surface_data.3",
    ]

    # Session 10 uses sufficient clip-tail window (>=24 lines) for 5-bracket dependency reloads
    s10_text = s10_path.read_text(encoding="utf-8")
    dr3 = s10_text.split('id = "dependency_reload.3"', 1)[1].split(
        'id = "dependency_reload.4"', 1
    )[0]
    dr4 = s10_text.split('id = "dependency_reload.4"', 1)[1]
    for block in (dr3, dr4):
        m_tail = re.search(r"/cua/bin/show clip-tail (\d+)", block)
        assert m_tail is not None and int(m_tail.group(1)) >= 24

    # Session 11 uses actual RC1 dock action (Window > Editor) and exact section/key persisted checks
    s11_text = s11_path.read_text(encoding="utf-8")
    assert "hideEditor" not in s11_text
    assert "Window > Hide Editor" not in s11_text
    assert "Window > Editor" in s11_text
    assert "/cua/bin/show conf editor/fontsize" in s11_text
    assert "/cua/bin/show conf 3dview/colorscheme" in s11_text
    assert "/cua/bin/show conf window/state" in s11_text

    # QA-09 fixtures exist under tests/cua/models (copied by cua_stage.sh & tests/Dockerfile)
    dat_path = CUA_DIR / "models" / "heightmap.dat"
    json_path = CUA_DIR / "models" / "sample_data.json"
    assert dat_path.is_file() and json_path.is_file()
    rows = [
        [float(x) for x in ln.split()]
        for ln in dat_path.read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    assert len(rows) >= 3 and len({len(r) for r in rows}) == 1
    parsed_json = json.loads(json_path.read_text(encoding="utf-8"))
    assert parsed_json["name"] == "bracket-alpha"
    assert parsed_json["count"] == 7
    assert parsed_json["dimensions"][0] == 42

    # context.md lists the new fixtures and permits --reset-window-settings & library on-disk edits
    ctx = (CUA_DIR / "context.md").read_text(encoding="utf-8")
    assert "heightmap.dat" in ctx and "sample_data.json" in ctx
    assert "--reset-window-settings" in ctx
    assert "multi-file dependency reload" in ctx

    # show.cmd_conf distinguishes empty reset keys (EMPTY) from mismatches (DIFFERENT) and hits (SAME)
    sub_home, ref_home = tmp_path / "hsub", tmp_path / "href"
    for h in (sub_home, ref_home):
        cp = h / ".config" / "OpenSCAD" / "OpenSCAD.conf"
        cp.parent.mkdir(parents=True, exist_ok=True)
        cp.write_text("[3dview]\ncolorscheme=Sunset\n")
    monkeypatch.setattr(
        show,
        "SIDES",
        (
            ("SUBMISSION", str(tmp_path), str(sub_home), ":2"),
            ("REFERENCE", str(tmp_path), str(ref_home), ":3"),
        ),
    )
    show.cmd_conf(["colorscheme"])
    out_same = capsys.readouterr().out
    assert "RESULT: SAME" in out_same and "colorscheme=Sunset" in out_same

    show.cmd_conf(["fontsize"])
    out_empty = capsys.readouterr().out
    assert "RESULT: EMPTY" in out_empty and "RESULT: SAME" not in out_empty

    # Binary / NUL-byte or invalid UTF-8 config files MUST fail (NEVER EMPTY or SAME!)
    sub_conf = sub_home / ".config" / "OpenSCAD" / "OpenSCAD.conf"
    for bad_bytes in (
        b"\x00fontsize=16\n",
        b"[3dview]\ncolorscheme=Sunset\n" + b"a" * 9000 + b"\x00fontsize=16\n",
        b"\xff\xfe[editor]\nfontsize=16\n",
    ):
        sub_conf.write_bytes(bad_bytes)
        show.cmd_conf(["fontsize"])
        out_bin = capsys.readouterr().out
        assert "RESULT: DIFFERENT" in out_bin
        assert "RESULT: EMPTY" not in out_bin and "RESULT: SAME" not in out_bin
        assert "non-text" in out_bin

    # Missing config file on one side also reports DIFFERENT (not EMPTY)
    sub_conf.unlink()
    show.cmd_conf(["fontsize"])
    out_miss = capsys.readouterr().out
    assert "RESULT: DIFFERENT" in out_miss and "missing" in out_miss

    # If submission failed to reset fontsize while reference did, cmd_conf reports DIFFERENT
    sub_conf.write_text("[3dview]\ncolorscheme=Sunset\n[editor]\nfontsize=16\n")
    show.cmd_conf(["fontsize"])
    out_diff = capsys.readouterr().out
    assert "RESULT: DIFFERENT" in out_diff


def test_qa10_replay_normal_render_stderr_enforcement(tmp_path: Path) -> None:
    master = tmp_path / "master"
    for d in ("data", "examples", "libraries", "gen"):
        (master / d).mkdir(parents=True)
    rec = tmp_path / "rec"
    cube = _make_cube_stl(10.0)
    cube_file = tmp_path / "cube.stl"
    cube_file.write_bytes(cube)

    def make_case(
        group: str,
        gold_stderr: str,
        *,
        stderr_stable: bool = True,
        argv: list[str] | None = None,
    ) -> dict:
        g_dir = rec / "files" / group / "1" / "0"
        (g_dir / "outputs" / "{OUT}").mkdir(parents=True, exist_ok=True)
        (g_dir / "outputs" / "{OUT}" / "x.stl").write_bytes(cube)
        (g_dir / "stderr").write_text(gold_stderr, encoding="utf-8")
        return {
            "group": group,
            "suite": "export",
            "name": group,
            "source": "gen",
            "steps": [{"argv": argv or ["-o", "{OUT}/x.stl"]}],
            "record": [
                {
                    "rc": 0,
                    "files": {"{OUT}/x.stl": {"size": len(cube)}},
                    "stable": {
                        "rc": True,
                        "stdout": True,
                        "stderr": stderr_stable,
                        "messages": True,
                        "files": {"{OUT}/x.stl": True},
                    },
                }
            ],
        }

    def make_cand(name: str, stderr_text: str) -> str:
        p = tmp_path / f"{name}.sh"
        body_py = json.dumps(stderr_text)
        p.write_text(
            "#!/bin/sh\n"
            f'cp "{cube_file}" "$2"\n'
            f"python3 -c 'import sys; sys.stderr.write({body_py})'\n"
            "exit 0\n",
            encoding="utf-8",
        )
        p.chmod(0o755)
        return str(p)

    # 1. Normal PolySet 3D STL export report
    polyset_gold = (
        "Geometries in cache: 1\n"
        "Geometry cache size in bytes: 728\n"
        "CGAL Polyhedrons in cache: 0\n"
        "CGAL cache size in bytes: 0\n"
        "Total rendering time: 0:00:00.004\n"
        "Top level object is a 3D object (PolySet):\n"
        "   Convex:       yes\n"
        "   Triangles:     12\n"
    )
    case_ps = make_case("qa10-polyset", polyset_gold)

    # (a) Identical report structure passes even when timing, cache, and facet/triangle counts differ
    cand_ok = make_cand(
        "cand_ok",
        "Geometries in cache: 9\n"
        "Geometry cache size in bytes: 99999\n"
        "CGAL Polyhedrons in cache: 2\n"
        "CGAL cache size in bytes: 4096\n"
        "Total rendering time: 0:00:03.987\n"
        "Top level object is a 3D object (PolySet):\n"
        "   Convex:       yes\n"
        "   Triangles:    240\n",
    )
    r_ok = replay.run_case(
        case_ps, str(rec), types.SimpleNamespace(candidate=cand_ok), str(master)
    )
    assert r_ok[0]["ok"] is True and r_ok[0]["checks"]["render-stderr"][0] is True

    # (b) Completely suppressed stderr on a normal export MUST FAIL
    cand_silent = make_cand("cand_silent", "")
    r_silent = replay.run_case(
        case_ps, str(rec), types.SimpleNamespace(candidate=cand_silent), str(master)
    )
    assert r_silent[0]["ok"] is False
    assert r_silent[0]["checks"]["render-stderr"][0] is False

    # (c) Changing 3D -> 2D MUST FAIL
    cand_2d = make_cand(
        "cand_2d",
        "Top level object is a 2D object (PolySet):\n"
        "   Convex:       yes\n"
        "   Triangles:     12\n",
    )
    r_2d = replay.run_case(
        case_ps, str(rec), types.SimpleNamespace(candidate=cand_2d), str(master)
    )
    assert r_2d[0]["ok"] is False and r_2d[0]["checks"]["render-stderr"][0] is False

    # (d) Changing Convex: yes -> no MUST FAIL
    cand_nonconvex = make_cand(
        "cand_nonconvex",
        "Top level object is a 3D object (PolySet):\n"
        "   Convex:       no\n"
        "   Triangles:     12\n",
    )
    r_nc = replay.run_case(
        case_ps, str(rec), types.SimpleNamespace(candidate=cand_nonconvex), str(master)
    )
    assert r_nc[0]["ok"] is False and r_nc[0]["checks"]["render-stderr"][0] is False

    # 2. Manifold / CGAL Nef status & simplicity parity
    cgal_gold = (
        "Top level object is a 3D object (Nef polyhedron):\n"
        "   Simple:     yes\n"
        "   Vertices:        8\n"
        "   Halfedges:      24\n"
        "   Edges:          12\n"
        "   Halffacets:     12\n"
        "   Facets:          6\n"
        "   Volumes:         2\n"
    )
    case_cgal = make_case("qa10-cgal", cgal_gold)
    cand_cgal_ok = make_cand(
        "cand_cgal_ok",
        "Top level object is a 3D object (Nef polyhedron):\n"
        "   Simple:     yes\n"
        "   Vertices:       32\n"
        "   Halfedges:      96\n"
        "   Edges:          48\n"
        "   Halffacets:     48\n"
        "   Facets:         24\n"
        "   Volumes:         2\n",
    )
    cand_cgal_bad = make_cand(
        "cand_cgal_bad", cgal_gold.replace("Simple:     yes", "Simple:     no")
    )
    assert (
        replay.run_case(
            case_cgal,
            str(rec),
            types.SimpleNamespace(candidate=cand_cgal_ok),
            str(master),
        )[0]["ok"]
        is True
    )
    assert (
        replay.run_case(
            case_cgal,
            str(rec),
            types.SimpleNamespace(candidate=cand_cgal_bad),
            str(master),
        )[0]["ok"]
        is False
    )

    # 3. Cache-only normal render report rejects completely suppressed stderr
    cache_only_gold = (
        "Geometries in cache: 1\n"
        "Geometry cache size in bytes: 728\n"
        "Total rendering time: 0:00:00.002\n"
    )
    case_cache = make_case("qa10-cache-only", cache_only_gold)
    cand_cache_ok = make_cand(
        "cand_cache_ok",
        "Geometries in cache: 4\nGeometry cache size in bytes: 2048\n",
    )
    assert (
        replay.run_case(
            case_cache,
            str(rec),
            types.SimpleNamespace(candidate=cand_cache_ok),
            str(master),
        )[0]["ok"]
        is True
    )
    r_cache_silent = replay.run_case(
        case_cache, str(rec), types.SimpleNamespace(candidate=cand_silent), str(master)
    )
    assert r_cache_silent[0]["ok"] is False
    assert r_cache_silent[0]["checks"]["render-stderr"][0] is False

    # 4. Unexpected extra output on a silent gold step MUST FAIL
    case_empty = make_case("qa10-empty-stderr", "")
    cand_noisy = make_cand("cand_noisy", "Unexpected error occurred\n")
    assert (
        replay.run_case(
            case_empty,
            str(rec),
            types.SimpleNamespace(candidate=cand_silent),
            str(master),
        )[0]["ok"]
        is True
    )
    r_noisy = replay.run_case(
        case_empty, str(rec), types.SimpleNamespace(candidate=cand_noisy), str(master)
    )
    assert (
        r_noisy[0]["ok"] is False and r_noisy[0]["checks"]["render-stderr"][0] is False
    )

    # 5. Backwards compatibility: unstable gold stderr skips render-stderr (no oracle false rejection)
    case_unstable = make_case("qa10-unstable", polyset_gold, stderr_stable=False)
    r_unstab = replay.run_case(
        case_unstable,
        str(rec),
        types.SimpleNamespace(candidate=cand_silent),
        str(master),
    )
    assert r_unstab[0]["ok"] is True and "render-stderr" not in r_unstab[0]["checks"]

    # 6. CSG preview normalized element counts normalize cleanly
    assert replay.normalise_render_stderr(
        "Compiling design (CSG Products normalization)...\nNormalized CSG tree has 4 elements\n"
    ) == replay.normalise_render_stderr(
        "Compiling design (CSG Products normalization)...\nNormalized CSG tree has 12 elements\n"
    )


def test_qa15_live_svg_use_never_rewards_timeout_and_requires_default_limit(
    tmp_path: Path, monkeypatch
) -> None:
    # Candidate timing out on unlimited SVG export MUST FAIL (never 'timeout' == 'timeout')
    gold_ok = tmp_path / "gold_ok.sh"
    gold_ok.write_text(
        '#!/bin/sh\nout=""\nunlim=0\ndbg=0\nwhile [ $# -gt 0 ]; do\n'
        '  case "$1" in\n    --debug) dbg=1; shift 2 ;;\n    --import-unlimit=svg-use) unlim=1; shift ;;\n    -o) out="$2"; shift 2 ;;\n    *) shift ;;\n  esac\n'
        'done\n[ "$dbg" = 1 ] && echo "DEBUG: csg" >&2\n'
        'case "$out" in\n  *.csg) echo "cube(10);" > "$out" ;;\n'
        '  *.svg) if [ "$unlim" = 1 ]; then printf \'<svg xmlns="http://www.w3.org/2000/svg" width="2mm" height="2mm" viewBox="0 0 2 2"><rect width="2" height="2"/></svg>\' > "$out"; else echo "ERROR: <use> elements generated too many shapes (101505, limit 100000); aborting" >&2; fi ;;\n'
        "esac\nexit 0\n"
    )
    gold_ok.chmod(0o755)

    cand_hang = tmp_path / "cand_hang.sh"
    cand_hang.write_text(
        '#!/bin/sh\nout=""\nunlim=0\ndbg=0\nwhile [ $# -gt 0 ]; do\n'
        '  case "$1" in\n    --debug) dbg=1; shift 2 ;;\n    --import-unlimit=svg-use) unlim=1; shift ;;\n    -o) out="$2"; shift 2 ;;\n    *) shift ;;\n  esac\n'
        'done\n[ "$dbg" = 1 ] && echo "DEBUG: csg" >&2\n'
        'case "$out" in\n  *.csg) echo "cube(10);" > "$out" ;;\n'
        '  *.svg) if [ "$unlim" = 1 ]; then sleep 10; else echo "ERROR: <use> limit" >&2; fi ;;\n'
        "esac\nexit 0\n"
    )
    cand_hang.chmod(0o755)

    cand_silent_default = tmp_path / "cand_silent_default.sh"
    cand_silent_default.write_text(
        '#!/bin/sh\nout=""\nunlim=0\ndbg=0\nwhile [ $# -gt 0 ]; do\n'
        '  case "$1" in\n    --debug) dbg=1; shift 2 ;;\n    --import-unlimit=svg-use) unlim=1; shift ;;\n    -o) out="$2"; shift 2 ;;\n    *) shift ;;\n  esac\n'
        'done\n[ "$dbg" = 1 ] && echo "DEBUG: csg" >&2\n'
        'case "$out" in\n  *.csg) echo "cube(10);" > "$out" ;;\n'
        '  *.svg) [ "$unlim" = 1 ] && printf \'<svg xmlns="http://www.w3.org/2000/svg" width="2mm" height="2mm" viewBox="0 0 2 2"><rect width="2" height="2"/></svg>\' > "$out" ;;\n'
        "esac\nexit 0\n"
    )
    cand_silent_default.chmod(0o755)

    monkeypatch.setattr(replay, "TIMEOUT", 0.5)
    recs_hang = replay.run_live_gold_checks(str(gold_ok), str(cand_hang), uid=0)
    svg_hang = next(r for r in recs_hang if r["name"] == "live-import-unlimit-svg-use")
    assert svg_hang["steps"][1]["ok"] is False
    assert "timed out" in svg_hang["steps"][1]["checks"]["rc"][1]

    # Candidate that suppresses default limit diagnostic when gold emitted one fails limit-diagnostic
    monkeypatch.setattr(replay, "TIMEOUT", 10)
    recs_sil = replay.run_live_gold_checks(
        str(gold_ok), str(cand_silent_default), uid=0
    )
    svg_sil = next(r for r in recs_sil if r["name"] == "live-import-unlimit-svg-use")
    assert svg_sil["steps"][0]["ok"] is False
    assert "limit-diagnostic" in svg_sil["steps"][0]["checks"]

    # Gold timing out on unlimited MUST raise RuntimeError rather than silently passing
    monkeypatch.setattr(replay, "TIMEOUT", 0.5)
    with pytest.raises(RuntimeError, match="timed out"):
        replay.run_live_gold_checks(str(cand_hang), str(cand_hang), uid=0)

    # Gold failing to reject default import (no-op) MUST raise RuntimeError
    gold_noop = tmp_path / "gold_noop.sh"
    gold_noop.write_text(
        '#!/bin/sh\nout=""\nwhile [ $# -gt 0 ]; do\n'
        '  case "$1" in -o) out="$2"; shift 2 ;; *) shift ;; esac\ndone\n'
        'case "$out" in\n  *.csg) echo "cube(10);" > "$out" ;;\n'
        '  *.svg) printf \'<svg xmlns="http://www.w3.org/2000/svg" width="2mm" height="2mm" viewBox="0 0 2 2"><rect width="2" height="2"/></svg>\' > "$out" ;;\n'
        "esac\nexit 0\n"
    )
    gold_noop.chmod(0o755)
    monkeypatch.setattr(replay, "TIMEOUT", 10)
    with pytest.raises(RuntimeError, match="failed to trigger limit"):
        replay.run_live_gold_checks(str(gold_noop), str(gold_noop), uid=0)


def test_qa16_compare_stl_strict_ascii_and_binary_validation() -> None:
    pytest.importorskip("trimesh")
    pytest.importorskip("scipy")

    bin_cube = _make_cube_stl(10.0)
    ascii_cube = (
        b"solid cube\n"
        b"  facet normal 0 0 -1\n    outer loop\n      vertex 0 0 0\n      vertex 10 10 0\n      vertex 10 0 0\n    endloop\n  endfacet\n"
        b"  facet normal 0 0 -1\n    outer loop\n      vertex 0 0 0\n      vertex 0 10 0\n      vertex 10 10 0\n    endloop\n  endfacet\n"
        b"  facet normal 0 0 1\n    outer loop\n      vertex 0 0 10\n      vertex 10 0 10\n      vertex 10 10 10\n    endloop\n  endfacet\n"
        b"  facet normal 0 0 1\n    outer loop\n      vertex 0 0 10\n      vertex 10 10 10\n      vertex 0 10 10\n    endloop\n  endfacet\n"
        b"  facet normal 0 -1 0\n    outer loop\n      vertex 0 0 0\n      vertex 10 0 0\n      vertex 10 0 10\n    endloop\n  endfacet\n"
        b"  facet normal 0 -1 0\n    outer loop\n      vertex 0 0 0\n      vertex 10 0 10\n      vertex 0 0 10\n    endloop\n  endfacet\n"
        b"  facet normal 0 1 0\n    outer loop\n      vertex 10 10 0\n      vertex 0 10 0\n      vertex 0 10 10\n    endloop\n  endfacet\n"
        b"  facet normal 0 1 0\n    outer loop\n      vertex 10 10 0\n      vertex 0 10 10\n      vertex 10 10 10\n    endloop\n  endfacet\n"
        b"  facet normal -1 0 0\n    outer loop\n      vertex 0 0 0\n      vertex 0 0 10\n      vertex 0 10 10\n    endloop\n  endfacet\n"
        b"  facet normal -1 0 0\n    outer loop\n      vertex 0 0 0\n      vertex 0 10 10\n      vertex 0 10 0\n    endloop\n  endfacet\n"
        b"  facet normal 1 0 0\n    outer loop\n      vertex 10 0 0\n      vertex 10 10 0\n      vertex 10 10 10\n    endloop\n  endfacet\n"
        b"  facet normal 1 0 0\n    outer loop\n      vertex 10 0 0\n      vertex 10 10 10\n      vertex 10 0 10\n    endloop\n  endfacet\n"
        b"endsolid cube\n"
    )
    assert compare.cmp_mesh(bin_cube, bin_cube, "stl")[0] is True
    assert compare.cmp_mesh(ascii_cube, ascii_cube, "stl")[0] is True
    assert compare.cmp_mesh(bin_cube, ascii_cube, "stl")[0] is False

    # Removing every 'endfacet' or every 'outer loop' or 'endsolid' MUST FAIL!
    no_endfacet = b"\n".join(
        ln for ln in ascii_cube.splitlines() if b"endfacet" not in ln
    )
    no_outer_loop = b"\n".join(
        ln for ln in ascii_cube.splitlines() if b"outer loop" not in ln
    )
    no_endsolid = b"\n".join(
        ln for ln in ascii_cube.splitlines() if b"endsolid" not in ln
    )
    for bad_stl in (no_endfacet, no_outer_loop, no_endsolid):
        ok_s, _ = compare.cmp_mesh(ascii_cube, bad_stl, "stl")
        assert ok_s is False, bad_stl[:80]
        ok_a, _ = compare.cmp_mesh(ascii_cube, bad_stl, "asciistl")
        assert ok_a is False

    # Truncated / extra-byte binary STL MUST FAIL!
    assert compare.cmp_mesh(bin_cube, bin_cube[:-2], "stl")[0] is False
    assert compare.cmp_mesh(bin_cube, bin_cube + b"\x00\x00", "binstl")[0] is False

    # Format mismatch when explicit asciistl / binstl requested MUST FAIL!
    assert compare.cmp_mesh(ascii_cube, bin_cube, "asciistl")[0] is False
    assert compare.cmp_mesh(bin_cube, ascii_cube, "binstl")[0] is False


def test_qa17_show_mesh_rotated_lid_and_dxf_mirrored_nameplate_rejected() -> None:
    pytest.importorskip("numpy")

    # 1. 3D enclosure + lid with asymmetric raised ridge: rotating lid 180 deg preserves
    # bounds, area, volume, watertightness, and 6-axis dir_area, yet MUST FAIL spatial surface check!
    def box_tris(
        x0: float,
        y0: float,
        z0: float,
        x1: float,
        y1: float,
        z1: float,
        flip_diag: bool = False,
    ) -> list[
        tuple[
            tuple[float, float, float],
            tuple[float, float, float],
            tuple[float, float, float],
        ]
    ]:
        v = [
            (x0, y0, z0),
            (x1, y0, z0),
            (x1, y1, z0),
            (x0, y1, z0),
            (x0, y0, z1),
            (x1, y0, z1),
            (x1, y1, z1),
            (x0, y1, z1),
        ]
        quads = [
            (0, 3, 2, 1),
            (4, 5, 6, 7),
            (0, 1, 5, 4),
            (2, 3, 7, 6),
            (0, 4, 7, 3),
            (1, 2, 6, 5),
        ]
        out = []
        for a, b, c, d in quads:
            if flip_diag:
                out.append((v[a], v[b], v[d]))
                out.append((v[b], v[c], v[d]))
            else:
                out.append((v[a], v[b], v[c]))
                out.append((v[a], v[c], v[d]))
        return out

    def pack_bin_stl(tris) -> bytes:
        buf = bytearray(b"enc".ljust(80, b" ") + struct.pack("<I", len(tris)))
        for p0, p1, p2 in tris:
            buf += struct.pack("<12fH", 0, 0, 0, *p0, *p1, *p2, 0)
        return bytes(buf)

    # Box [0..64, 0..44, 0..27] + lid [74..138, 0..44, 0..2] + embossed asymmetric bar on lid at [80..95, 8..14, 2..2.6]
    def make_enclosure(rotate_lid_180: bool = False, flip_diag: bool = False) -> bytes:
        tris = box_tris(0, 0, 0, 64, 44, 27, flip_diag=flip_diag)
        lid_tris = box_tris(74, 0, 0, 138, 44, 2, flip_diag=flip_diag)
        emboss_tris = box_tris(80, 8, 2, 95, 14, 2.6, flip_diag=flip_diag)
        if rotate_lid_180:
            cx, cy = 106.0, 22.0

            def rot(p):
                return (2 * cx - p[0], 2 * cy - p[1], p[2])

            lid_tris = [(rot(a), rot(b), rot(c)) for a, b, c in lid_tris]
            emboss_tris = [(rot(a), rot(b), rot(c)) for a, b, c in emboss_tris]
        return pack_bin_stl(tris + lid_tris + emboss_tris)

    m_ref = show.inspect_mesh("stl", make_enclosure(rotate_lid_180=False))
    m_retri = show.inspect_mesh(
        "stl", make_enclosure(rotate_lid_180=False, flip_diag=True)
    )
    m_rot = show.inspect_mesh("stl", make_enclosure(rotate_lid_180=True))
    assert m_ref["ok"] and m_retri["ok"] and m_rot["ok"]

    ok_retri, det_retri = show._meshes_match(m_retri, m_ref)
    assert ok_retri is True, det_retri
    ok_rot, det_rot = show._meshes_match(m_rot, m_ref)
    assert ok_rot is False and "spatially" in det_rot, det_rot

    # 2. 2D DXF nameplate with asymmetric engraved hole: horizontally mirrored DXF preserves
    # bounds, net area, perimeter, and contour count, yet MUST FAIL spatial contour check!
    def make_dxf(rings: list[list[tuple[float, float]]]) -> bytes:
        lines = ["0", "SECTION", "2", "ENTITIES"]
        for ring in rings:
            lines += ["0", "LWPOLYLINE", "70", "1"]
            for x, y in ring:
                lines += ["10", f"{x:.6f}", "20", f"{y:.6f}"]
        lines += ["0", "ENDSEC", "0", "EOF", ""]
        return "\n".join(lines).encode("utf-8")

    outer = [(0.0, 0.0), (120.0, 0.0), (120.0, 40.0), (0.0, 40.0)]
    # Asymmetric engraved "L" cutout on the left half
    engraving = [
        (15.0, 10.0),
        (45.0, 10.0),
        (45.0, 16.0),
        (23.0, 16.0),
        (23.0, 32.0),
        (15.0, 32.0),
    ]
    engraving_mirrored = [(120.0 - x, y) for x, y in engraving]
    d_ref = show.inspect_dxf(make_dxf([outer, engraving]))
    d_reordered = show.inspect_dxf(make_dxf([engraving, outer]))
    d_mirrored = show.inspect_dxf(make_dxf([outer, engraving_mirrored]))
    assert d_ref["ok"] and d_reordered["ok"] and d_mirrored["ok"]
    assert abs(d_ref["area"] - d_mirrored["area"]) < 1e-6
    assert abs(d_ref["perimeter"] - d_mirrored["perimeter"]) < 1e-6

    ok_reord, det_reord = show._dxf_matches(d_reordered, d_ref)
    assert ok_reord is True, det_reord
    ok_mir, det_mir = show._dxf_matches(d_mirrored, d_ref)
    assert ok_mir is False and "spatially" in det_mir, det_mir


def test_qa18_summary_json_rejects_bogus_strings_and_candidate_sentinels_via_replay(
    tmp_path: Path,
) -> None:
    gold_full = {
        "time": {
            "time": "0:00:00.012",
            "total": 12,
            "milliseconds": 12,
            "seconds": 0,
            "minutes": 0,
            "hours": 0,
        },
        "cache": {"geometry_cache": {"size": 1, "bytes": 100}},
        "geometry": {"dimensions": 3, "simple": True, "vertices": 8, "facets": 12},
        "bounding_box": {"min": [0, 0, 0], "max": [10, 10, 10]},
    }
    gold_recorded = json.loads(
        record.normalise(json.dumps(gold_full).encode(), "sum.json", lambda s: s)
    )

    # Direct compare.cmp_json rejections
    cand_bogus_time = {
        **gold_full,
        "time": {k: "bogus" for k in gold_full["time"]},
    }
    cand_sentinel_time = {
        **gold_full,
        "time": {k: "<VOLATILE_TIME>" for k in gold_full["time"]},
    }
    cand_sentinel_geom = {
        **gold_full,
        "geometry": {
            "dimensions": 3,
            "simple": True,
            "vertices": "<VOLATILE_NUM>",
            "facets": "<VOLATILE_NUM>",
        },
    }
    cand_sentinel_cache = {
        **gold_full,
        "cache": {"geometry_cache": {"size": "<VOLATILE_NUM>", "bytes": 100}},
    }
    for bad in (
        cand_bogus_time,
        cand_sentinel_time,
        cand_sentinel_geom,
        cand_sentinel_cache,
    ):
        assert compare.cmp_json(gold_recorded, bad) is False, bad
        assert compare.cmp_json(gold_full, bad) is False, bad

    assert replay._has_valid_summary_time(json.dumps(cand_bogus_time).encode()) is False
    assert (
        replay._has_valid_summary_time(json.dumps(cand_sentinel_time).encode()) is False
    )
    assert replay._has_valid_summary_time(json.dumps(gold_full).encode()) is True

    # Complete replay.run_case path (--summary=all --summary-file -)
    master = tmp_path / "master"
    for d in ("data", "examples", "libraries", "gen"):
        (master / d).mkdir(parents=True)
    rec = tmp_path / "rec"
    g_dir = rec / "files" / "qa18-sum" / "1" / "0"
    g_dir.mkdir(parents=True)
    gold_bytes = record.normalise(json.dumps(gold_full).encode(), "stdout", lambda s: s)
    (g_dir / "stdout").write_bytes(gold_bytes)
    (g_dir / "stderr").write_text("")
    case = {
        "group": "qa18-sum",
        "suite": "summary",
        "name": "summary-all-strict",
        "source": "gen",
        "steps": [{"argv": ["--summary=all", "--summary-file=-", "{DATA}/m.scad"]}],
        "record": [
            {
                "rc": 0,
                "stdout_size": len(gold_bytes),
                "files": {},
                "stable": {"rc": True, "stdout": True, "stderr": True, "files": {}},
            }
        ],
    }

    def run_cand(payload: dict) -> dict:
        p = tmp_path / f"cand_{abs(hash(json.dumps(payload, sort_keys=True)))}.sh"
        body = json.dumps(json.dumps(payload))
        p.write_text(
            f"#!/bin/sh\npython3 -c 'import sys; sys.stdout.write({body})'\nexit 0\n"
        )
        p.chmod(0o755)
        return replay.run_case(
            case, str(rec), types.SimpleNamespace(candidate=str(p)), str(master)
        )[0]

    assert run_cand(gold_full)["ok"] is True
    assert run_cand(cand_bogus_time)["ok"] is False
    assert run_cand(cand_sentinel_time)["ok"] is False
    assert run_cand(cand_sentinel_geom)["ok"] is False
    assert run_cand(cand_sentinel_cache)["ok"] is False


def test_qa19_qa20_qa22_and_session_02_03_04_06_09_regressions(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    # 1. [QA-19 / missing-31] show backups + files_tabs.10
    s08 = (CUA_DIR / "sessions" / "08-files-tabs.toml").read_text(encoding="utf-8")
    assert 'id = "files_tabs.10"' in s08 and "/cua/bin/show backups" in s08

    sub_h, ref_h = tmp_path / "bsub", tmp_path / "bref"
    sub_bdir = sub_h / ".local" / "share" / "OpenSCAD" / "backups"
    ref_bdir = ref_h / ".local" / "share" / "OpenSCAD" / "backups"
    sub_bdir.mkdir(parents=True)
    ref_bdir.mkdir(parents=True)
    monkeypatch.setattr(
        show,
        "SIDES",
        (
            ("SUBMISSION", str(tmp_path), str(sub_h), ":2"),
            ("REFERENCE", str(tmp_path), str(ref_h), ":3"),
        ),
    )
    # Empty backups dir on both sides -> SAME
    show.cmd_backups([])
    assert "RESULT: SAME" in capsys.readouterr().out

    # Different random temp tokens with identical source + equivalent JSON -> SAME
    (sub_bdir / "enclosure-backup-aBcDeF12.scad").write_text("cube(10);\n// T1\n")
    (ref_bdir / "enclosure-backup-XyZ98765.scad").write_text("cube(10);\n// T1\n")
    (sub_bdir / "enclosure-backup-aBcDeF12.json").write_text(
        '{"parameterSets":{"s":{"a":1}}}\n'
    )
    (ref_bdir / "enclosure-backup-XyZ98765.json").write_text(
        '{\n  "parameterSets": {"s": {"a": 1}}\n}\n'
    )
    show.cmd_backups([])
    out_b_ok = capsys.readouterr().out
    assert "RESULT: SAME" in out_b_ok and "enclosure-backup-<ID>.scad" in out_b_ok

    # Differing backup source -> DIFFERENT
    (sub_bdir / "enclosure-backup-aBcDeF12.scad").write_text("cube(99);\n")
    show.cmd_backups([])
    assert "RESULT: DIFFERENT" in capsys.readouterr().out

    # 2. [QA-20 / 11/reset-ini-section] show conf exact section/key & opaque state presence
    csub = sub_h / ".config" / "OpenSCAD" / "OpenSCAD.conf"
    cref = ref_h / ".config" / "OpenSCAD" / "OpenSCAD.conf"
    csub.parent.mkdir(parents=True, exist_ok=True)
    cref.parent.mkdir(parents=True, exist_ok=True)
    csub.write_text(
        "[3dview]\ncolorscheme=Sunset\n[editor]\nfontsize=16\n"
        "[window]\nstate=@ByteArray(SUB_BYTES_AAA)\n"
    )
    cref.write_text(
        "[3dview]\ncolorscheme=Sunset\n[editor]\nfontsize=16\n"
        "[window]\nstate=@ByteArray(REF_DIFFERENT_BYTES_BBB)\n"
    )
    show.cmd_conf(["window/state"])
    out_ws = capsys.readouterr().out
    assert "[window] state=<present" in out_ws and "RESULT: SAME" in out_ws

    # Key under wrong INI section MUST NOT match exact section/key lookup!
    csub.write_text("[other]\nstate=@ByteArray(SUB_BYTES_AAA)\n")
    show.cmd_conf(["window/state"])
    assert "RESULT: DIFFERENT" in capsys.readouterr().out

    # 3. [04-design-from-scratch/design-work-path] side-scoped path normalization with directory boundary
    monkeypatch.setattr(
        show,
        "SIDES",
        (
            ("SUBMISSION", "/cua/sub", "/cua/home-sub", ":2"),
            ("REFERENCE", "/cua/ref", "/cua/home-ref", ":3"),
        ),
    )
    assert show.as_compared('import("/cua/ref/scratch.stl");') != show.as_compared(
        'import("/cua/sub/scratch.stl");'
    )
    assert (
        show.as_compared('import("/cua/sub/scratch.stl");', side="SUBMISSION")[0]
        == 'import("{WORK}/scratch.stl");'
    )
    assert (
        show.as_compared('import("/cua/ref/scratch.stl");', side="SUBMISSION")[0]
        == 'import("/cua/ref/scratch.stl");'
    )
    # Directory boundary prevents /cua/sub2 from matching /cua/sub
    assert (
        show.as_compared('import("/cua/sub2/scratch.stl");', side="SUBMISSION")[0]
        == 'import("/cua/sub2/scratch.stl");'
    )
    with mock.patch.object(
        show,
        "run_checked",
        side_effect=[
            (True, 'import("/cua/ref/scratch.stl");\n', ""),
            (True, 'import("/cua/ref/scratch.stl");\n', ""),
        ],
    ):
        show.cmd_clip([])
    assert "RESULT: DIFFERENT" in capsys.readouterr().out

    with mock.patch.object(
        show,
        "run_checked",
        side_effect=[
            (True, 'import("/cua/sub/scratch.stl");\n', ""),
            (True, 'import("/cua/ref/scratch.stl");\n', ""),
        ],
    ):
        show.cmd_clip([])
    assert "RESULT: SAME" in capsys.readouterr().out

    # 4. [06-export/export-png-size] exact dimensions enforced by show.compare_png_bytes / show.cmd_png
    png_ref = _make_png(size=(796, 539), fg_box=(100, 100, 300, 300))
    png_wrong_w = _make_png(size=(770, 539), fg_box=(100, 100, 300, 300))
    ok_sz, det_sz, _, _ = show.compare_png_bytes(png_wrong_w, png_ref)
    assert ok_sz is False and "dimensions differ: 770x539 vs 796x539" in det_sz

    # 5. [QA-22 & Sessions 02, 03, 09, 11] hygiene checks
    instr = (TASK_ROOT / "instruction.md").read_text(encoding="utf-8")
    assert "Tab and Space move from the default Save All" not in instr
    assert "gi.repository.Atspi" not in instr
    assert "QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1" in instr

    s02 = (CUA_DIR / "sessions" / "02-editor.toml").read_text(encoding="utf-8")
    assert "Escape" in s02 and "Ctrl+Shift+Space" in s02
    s03 = (CUA_DIR / "sessions" / "03-errors.toml").read_text(encoding="utf-8")
    assert "Shift+End" in s03 and "without clicking" in s03
    s09 = (
        CUA_DIR / "sessions" / "09-design-windows-measurement-heavy-render.toml"
    ).read_text(encoding="utf-8")
    assert "xdotool key F6 sleep 3 mousemove X Y click 1" in s09
    s11 = (
        CUA_DIR / "sessions" / "11-export-guards-window-reset-data-open.toml"
    ).read_text(encoding="utf-8")
    assert "restart both programs normally once" in s11


def test_aud001_3mf_requires_exact_model_relationship_uri(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    """[AUD-001] Both compare.py and show.py reject mutated 3MF 3dmodel relationship URIs."""
    sub, ref = tmp_path / "sub", tmp_path / "ref"
    sub.mkdir()
    ref.mkdir()
    monkeypatch.setattr(
        show,
        "SIDES",
        (
            ("SUBMISSION", str(sub), str(sub), ":2"),
            ("REFERENCE", str(ref), str(ref), ":3"),
        ),
    )
    xml = _make_3mf_xml("inch", "2026-12-24T00:00:00Z")

    def _pack(
        target: str,
        rel_type: str,
        rels_ns: str = "http://schemas.openxmlformats.org/package/2006/relationships",
        target_mode: str | None = None,
    ) -> bytes:
        buf = io.BytesIO()
        tm_attr = f' TargetMode="{target_mode}"' if target_mode is not None else ""
        rels = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            f'<Relationships xmlns="{rels_ns}">'
            f'<Relationship Target="{target}" Id="rel0" Type="{rel_type}"{tm_attr}/>'
            "</Relationships>"
        )
        member = target.lstrip("/")
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("[Content_Types].xml", _OPC_CONTENT_TYPES_XML)
            z.writestr("_rels/.rels", rels)
            z.writestr(member, xml)
        return buf.getvalue()

    valid_uri = "http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"
    valid_pkg = _pack("/3D/3dmodel.model", valid_uri)
    internal_pkg = _pack("/3D/3dmodel.model", valid_uri, target_mode="Internal")
    alt_pkg = _pack("/3D/custom_start.model", valid_uri)
    bad_suffix_pkg = _pack("/3D/3dmodel.model", valid_uri + "broken")
    bad_case_path_pkg = _pack(
        "/3D/3dmodel.model",
        "http://schemas.microsoft.com/3dmanufacturing/2013/01/3DModel",
    )
    bad_ns_pkg = _pack(
        "/3D/3dmodel.model",
        valid_uri,
        rels_ns="http://schemas.openxmlformats.org/package/2006/unrelated",
    )
    bad_external_pkg = _pack("/3D/3dmodel.model", valid_uri, target_mode="External")
    bad_port_pkg = _pack(
        "/3D/3dmodel.model",
        "http://schemas.microsoft.com:bad/3dmanufacturing/2013/01/3dmodel",
    )
    bad_bracket_pkg = _pack(
        "/3D/3dmodel.model",
        "http://[schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel",
    )
    bad_prefix_pkg = _pack(
        "/3D/3dmodel.model",
        "https://evil.example/schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel",
    )

    # compare._resolve_3mf_rels_target
    with zipfile.ZipFile(io.BytesIO(valid_pkg)) as z:
        assert compare._resolve_3mf_rels_target(z) == ("3D/3dmodel.model", None)
    with zipfile.ZipFile(io.BytesIO(internal_pkg)) as z:
        assert compare._resolve_3mf_rels_target(z) == ("3D/3dmodel.model", None)
    with zipfile.ZipFile(io.BytesIO(alt_pkg)) as z:
        assert compare._resolve_3mf_rels_target(z) == ("3D/custom_start.model", None)
    bad_pkgs = (
        bad_suffix_pkg,
        bad_case_path_pkg,
        bad_ns_pkg,
        bad_external_pkg,
        bad_port_pkg,
        bad_bracket_pkg,
        bad_prefix_pkg,
    )
    for bad in bad_pkgs:
        with zipfile.ZipFile(io.BytesIO(bad)) as z:
            tgt, err = compare._resolve_3mf_rels_target(z)
            assert tgt is None and err is not None

    # show._resolve_3mf_rels_target and show.cmd_zip
    (ref / "x.3mf").write_bytes(valid_pkg)
    for good in (valid_pkg, internal_pkg, alt_pkg):
        (sub / "x.3mf").write_bytes(good)
        show.cmd_zip(["x.3mf", "3D/3dmodel.model", "6"])
        assert "RESULT: SAME" in capsys.readouterr().out

    for bad in bad_pkgs:
        (sub / "x.3mf").write_bytes(bad)
        show.cmd_zip(["x.3mf", "3D/3dmodel.model", "6"])
        out_bad = capsys.readouterr().out
        assert "RESULT: DIFFERENT" in out_bad

    # Full compare.cmp_mesh check when trimesh/numpy are available
    if importlib.util.find_spec("trimesh") and importlib.util.find_spec("numpy"):
        ok_alt, det_alt = compare.cmp_mesh(valid_pkg, alt_pkg, "3mf")
        assert ok_alt is True, det_alt
        ok_int, det_int = compare.cmp_mesh(valid_pkg, internal_pkg, "3mf")
        assert ok_int is True, det_int
        for bad in (
            bad_suffix_pkg,
            bad_case_path_pkg,
            bad_ns_pkg,
            bad_external_pkg,
            bad_port_pkg,
            bad_bracket_pkg,
        ):
            ok_bad, det_bad = compare.cmp_mesh(valid_pkg, bad, "3mf")
            assert ok_bad is False, det_bad


def test_aud002_source_allows_qrect_ops_with_qpainterpath_import(
    tmp_path: Path,
) -> None:
    """[AUD-002] Python GUI modules using QRect.united alongside QPainterPath pass; QPainterPath ops fail."""
    clean_proj = tmp_path / "clean_gui"
    clean_proj.mkdir()
    (clean_proj / "editor.py").write_text(
        "from PySide6.QtGui import QPainterPath\n"
        "from PySide6.QtCore import QRect, QRectF\n"
        "\n"
        "def repaint_box(old: QRect, new: QRect) -> QRect:\n"
        "    return old.united(new)\n"
        "\n"
        "def repaint_padded(old: QRect, b, pad: bool):\n"
        "    if pad:\n"
        "        a = old.adjusted(-1, -1, 1, 1)\n"
        "    else:\n"
        "        a = old\n"
        "    return a.united(b)\n"
        "\n"
        "def repaint_try(old: QRect, b):\n"
        "    try:\n"
        "        a = old.adjusted(-1, -1, 1, 1)\n"
        "    except ValueError:\n"
        "        a = old\n"
        "    return a.united(b)\n"
        "\n"
        "def repaint_loop_break(items):\n"
        "    for _ in items:\n"
        "        a = QRect(0, 0, 10, 10)\n"
        "        b = QRect(5, 5, 10, 10)\n"
        "        break\n"
        "    else:\n"
        "        return QRect()\n"
        "    return a.united(b)\n"
        "\n"
        "def repaint_loop_break_untyped_arg(items, b):\n"
        "    for _ in items:\n"
        "        a = QRect(0, 0, 10, 10)\n"
        "        break\n"
        "    else:\n"
        "        return QRect()\n"
        "    return a.united(b)\n"
        "\n"
        "def repaint_while_true(b):\n"
        "    while True:\n"
        "        a = QRect(0, 0, 10, 10)\n"
        "        break\n"
        "    return a.united(b)\n"
        "\n"
        "class Canvas:\n"
        "    def __init__(self) -> None:\n"
        "        self._dirty = QRectF(0.0, 0.0, 10.0, 10.0)\n"
        "        self._outline = QPainterPath()\n"
        "        self._outline.addRoundedRect(0, 0, 10, 10, 2, 2)\n"
        "    def mark(self, box: QRectF) -> QRectF:\n"
        "        self._dirty = self._dirty.united(box).intersected(QRectF(0, 0, 50, 50))\n"
        "        return self._dirty\n",
        encoding="utf-8",
    )
    rej, _ = source.prepare_source(clean_proj)
    assert rej is None, f"Legitimate QRect GUI code falsely rejected: {rej}"

    # Actual QPainterPath / QPolygonF set operations MUST STILL BE REJECTED
    bad_cases = [
        (
            "path_ctor.py",
            (
                "from PySide6.QtGui import QPainterPath\n"
                "from PySide6.QtCore import QRect\n"
                "def f(a: QPainterPath, b: QPainterPath):\n"
                "    return a.united(b)\n"
            ),
        ),
        (
            "path_assign.py",
            (
                "from PySide6.QtGui import QPainterPath as PP\n"
                "p = PP()\n"
                "q = PP()\n"
                "r = p.subtracted(q)\n"
            ),
        ),
        (
            "poly_ctor.py",
            (
                "from PyQt6.QtGui import QPolygonF\n"
                "r = QPolygonF().intersected(QPolygonF())\n"
            ),
        ),
        (
            "path_op.py",
            (
                "from PySide6.QtGui import QPainterPath\n"
                "def f(a: QPainterPath, b: QPainterPath):\n"
                "    return a | b\n"
            ),
        ),
        (
            "path_simplified.py",
            (
                "from PySide6.QtGui import QPainterPath\n"
                "p = QPainterPath()\n"
                "q = p.simplified()\n"
            ),
        ),
        (
            "path_branch_merge.py",
            (
                "from PySide6.QtGui import QPainterPath\n"
                "from PySide6.QtCore import QRect\n"
                "def f(old: QRect, b, pad: bool):\n"
                "    if pad:\n"
                "        a = QPainterPath()\n"
                "    else:\n"
                "        a = old\n"
                "    return a.united(b)\n"
            ),
        ),
        (
            "path_loop_break.py",
            (
                "from PySide6.QtGui import QPainterPath\n"
                "from PySide6.QtCore import QRect\n"
                "def f(items, b):\n"
                "    for _ in items:\n"
                "        a = QPainterPath()\n"
                "        break\n"
                "    else:\n"
                "        return QRect()\n"
                "    return a.united(b)\n"
            ),
        ),
        (
            "path_while_true.py",
            (
                "from PySide6.QtGui import QPainterPath\n"
                "def f(b):\n"
                "    while True:\n"
                "        a = QPainterPath()\n"
                "        break\n"
                "    return a.united(b)\n"
            ),
        ),
    ]
    for idx, (fname, code) in enumerate(bad_cases):
        bad_proj = tmp_path / f"bad_{idx}"
        bad_proj.mkdir()
        (bad_proj / fname).write_text(code, encoding="utf-8")
        rej_bad, _ = source.prepare_source(bad_proj)
        assert rej_bad is not None and "polygon set operations" in rej_bad, (
            fname,
            rej_bad,
        )


def test_aud003_png_decoders_reject_missing_iend_and_bad_crc() -> None:
    """[AUD-003] Both show.decode_png and compare._decode_png_rgba reject truncated/corrupt PNG chunks."""
    valid_png = _make_png(size=(32, 32), fg_box=(4, 4, 24, 24))
    missing_iend = valid_png[:-12]
    trailing_bytes = valid_png + b"\x00"
    # Flip a byte inside the final IDAT CRC (4 bytes right before the 12-byte IEND chunk)
    corrupt_crc = bytearray(valid_png)
    corrupt_crc[-13] ^= 0xFF
    corrupt_crc_bytes = bytes(corrupt_crc)

    # Valid PNG decodes cleanly in both decoders
    rgba_s, frames_s, summary_s = show.decode_png(valid_png)
    assert rgba_s is not None and frames_s == 1 and "decoded PNG: 32x32" in summary_s
    rgba_c, frames_c, err_c = compare._decode_png_rgba(valid_png, "candidate")
    assert rgba_c is not None and frames_c == 1 and err_c == ""

    # Truncated PNG missing terminal IEND chunk MUST fail in both decoders
    rgba_s_trunc, _, err_s_trunc = show.decode_png(missing_iend)
    assert rgba_s_trunc is None and "IEND" in err_s_trunc, err_s_trunc
    rgba_c_trunc, _, err_c_trunc = compare._decode_png_rgba(missing_iend, "candidate")
    assert rgba_c_trunc is None and "IEND" in err_c_trunc, err_c_trunc

    # Corrupted CRC MUST fail in both decoders
    rgba_s_crc, _, err_s_crc = show.decode_png(corrupt_crc_bytes)
    assert rgba_s_crc is None and "CRC" in err_s_crc, err_s_crc
    rgba_c_crc, _, err_c_crc = compare._decode_png_rgba(corrupt_crc_bytes, "candidate")
    assert rgba_c_crc is None and "CRC" in err_c_crc, err_c_crc

    # Trailing garbage after IEND MUST fail in both decoders
    rgba_s_tr, _, err_s_tr = show.decode_png(trailing_bytes)
    assert rgba_s_tr is None and "trailing" in err_s_tr, err_s_tr
    rgba_c_tr, _, err_c_tr = compare._decode_png_rgba(trailing_bytes, "candidate")
    assert rgba_c_tr is None and "trailing" in err_c_tr, err_c_tr

    # Full comparison paths also reject missing IEND when numpy is available
    if importlib.util.find_spec("numpy"):
        ok_s, det_s, _, _ = show.compare_png_bytes(missing_iend, valid_png)
        assert ok_s is False and "IEND" in det_s, det_s
        ok_c, det_c = compare.cmp_png(valid_png, missing_iend)
        assert ok_c is False and "IEND" in det_c, det_c


def test_aud01_summary_time_six_format_oracle_and_missing_time(
    tmp_path: Path,
) -> None:
    """[AUD-01] Non-render outputs with empty stdout pass their own summary-time oracle; render JSON still requires valid time."""
    master = tmp_path / "master"
    for d in ("data", "examples", "libraries", "gen"):
        (master / d).mkdir(parents=True)
    rec = tmp_path / "rec"
    (master / "gen" / "box.scad").write_text("cube(10);\n", encoding="utf-8")

    # 1. Five non-render formats (AST, ECHO, CSG, TERM, PARAM): RC1 writes output file + empty stdout
    non_render = [
        ("ast", b"cube(10);\n"),
        ("echo", b""),
        ("csg", b"cube(size = [10, 10, 10], center = false);\n"),
        ("term", b"cube(size = [10, 10, 10], center = false);\n"),
        ("param", b'{"parameters": [], "title": "box"}\n'),
    ]
    for fmt, body in non_render:
        grp = f"sum-nr-{fmt}"
        g_dir = rec / "files" / grp / "1" / "0"
        (g_dir / "outputs" / "{OUT}").mkdir(parents=True)
        (g_dir / "stdout").write_bytes(b"")
        (g_dir / "stderr").write_text("", encoding="utf-8")
        out_rel = f"{{OUT}}/out.{fmt}"
        (g_dir / "outputs" / "{OUT}" / f"out.{fmt}").write_bytes(body)
        payload_file = tmp_path / f"payload_{fmt}"
        payload_file.write_bytes(body)

        oracle_bin = tmp_path / f"oracle_{fmt}.sh"
        oracle_bin.write_text(
            f'#!/bin/sh\nout=""\nwhile [ $# -gt 0 ]; do\n'
            f'  case "$1" in -o) out="$2"; shift 2 ;; *) shift ;; esac\ndone\n'
            f'cp "{payload_file}" "$out"\nexit 0\n',
            encoding="utf-8",
        )
        oracle_bin.chmod(0o755)
        case = {
            "group": grp,
            "suite": "summary",
            "name": f"summary-time-{fmt}",
            "source": "gen",
            "steps": [
                {
                    "argv": [
                        "--summary",
                        "time",
                        "--summary-file=-",
                        "-o",
                        out_rel,
                        "{GEN}/box.scad",
                    ]
                }
            ],
            "record": [
                {
                    "rc": 0,
                    "stdout_size": 0,
                    "files": {out_rel: {"size": len(body)}},
                    "stable": {
                        "rc": True,
                        "stdout": True,
                        "stderr": True,
                        "files": {out_rel: True},
                    },
                }
            ],
        }
        res_ok = replay.run_case(
            case,
            str(rec),
            types.SimpleNamespace(candidate=str(oracle_bin)),
            str(master),
        )
        assert res_ok[0]["ok"] is True, (fmt, res_ok[0]["checks"])
        assert res_ok[0]["checks"]["stdout"][0] is True, (fmt, res_ok[0]["checks"])

        # Candidate emitting spurious stdout when oracle wrote none MUST still fail
        noisy_bin = tmp_path / f"noisy_{fmt}.sh"
        noisy_bin.write_text(
            f'#!/bin/sh\nout=""\nwhile [ $# -gt 0 ]; do\n'
            f'  case "$1" in -o) out="$2"; shift 2 ;; *) shift ;; esac\ndone\n'
            f'cp "{payload_file}" "$out"\nprintf \'{{"time": {{"time": "0:00:00.001"}}}}\\n\'\nexit 0\n',
            encoding="utf-8",
        )
        noisy_bin.chmod(0o755)
        res_noisy = replay.run_case(
            case, str(rec), types.SimpleNamespace(candidate=str(noisy_bin)), str(master)
        )
        assert res_noisy[0]["ok"] is False, (fmt, res_noisy[0]["checks"])

    # 2. Render format (STL) with recorded summary JSON (including legacy stripped `{}`):
    #    valid time JSON passes, missing time section fails!
    cube_stl = _make_cube_stl(10.0)
    stl_file = tmp_path / "cube.stl"
    stl_file.write_bytes(cube_stl)
    for tag, gold_stdout in (
        (
            "full",
            (
                b'{"time": {"time": "<VOLATILE_TIME>", "total": "<VOLATILE_TIME>", '
                b'"milliseconds": "<VOLATILE_TIME>", "seconds": "<VOLATILE_TIME>", '
                b'"minutes": "<VOLATILE_TIME>", "hours": "<VOLATILE_TIME>"}}\n'
            ),
        ),
        ("legacy_stripped", b"{}\n"),
    ):
        grp = f"sum-stl-{tag}"
        g_dir = rec / "files" / grp / "1" / "0"
        (g_dir / "outputs" / "{OUT}").mkdir(parents=True)
        (g_dir / "stdout").write_bytes(gold_stdout)
        (g_dir / "stderr").write_text("", encoding="utf-8")
        (g_dir / "outputs" / "{OUT}" / "out.stl").write_bytes(cube_stl)
        case_stl = {
            "group": grp,
            "suite": "summary",
            "name": f"summary-time-stl-{tag}",
            "source": "gen",
            "steps": [
                {
                    "argv": [
                        "--summary",
                        "time",
                        "--summary-file=-",
                        "-o",
                        "{OUT}/out.stl",
                        "{GEN}/box.scad",
                    ]
                }
            ],
            "record": [
                {
                    "rc": 0,
                    "stdout_size": len(gold_stdout),
                    "files": {"{OUT}/out.stl": {"size": len(cube_stl)}},
                    "stable": {
                        "rc": True,
                        "stdout": True,
                        "stderr": True,
                        "files": {"{OUT}/out.stl": True},
                    },
                }
            ],
        }
        good_stl_bin = tmp_path / f"good_stl_{tag}.sh"
        good_stl_bin.write_text(
            f'#!/bin/sh\nout=""\nwhile [ $# -gt 0 ]; do\n'
            f'  case "$1" in -o) out="$2"; shift 2 ;; *) shift ;; esac\ndone\n'
            f'cp "{stl_file}" "$out"\n'
            f'printf \'{{"time": {{"time": "0:00:00.042", "total": 42, "milliseconds": 42, "seconds": 0, "minutes": 0, "hours": 0}}}}\\n\'\nexit 0\n',
            encoding="utf-8",
        )
        good_stl_bin.chmod(0o755)
        res_good = replay.run_case(
            case_stl,
            str(rec),
            types.SimpleNamespace(candidate=str(good_stl_bin)),
            str(master),
        )
        assert res_good[0]["ok"] is True, (tag, res_good[0]["checks"])

        bad_stl_bin = tmp_path / f"bad_stl_{tag}.sh"
        bad_stl_bin.write_text(
            f'#!/bin/sh\nout=""\nwhile [ $# -gt 0 ]; do\n'
            f'  case "$1" in -o) out="$2"; shift 2 ;; *) shift ;; esac\ndone\n'
            f'cp "{stl_file}" "$out"\nprintf \'{{}}\\n\'\nexit 0\n',
            encoding="utf-8",
        )
        bad_stl_bin.chmod(0o755)
        res_bad = replay.run_case(
            case_stl,
            str(rec),
            types.SimpleNamespace(candidate=str(bad_stl_bin)),
            str(master),
        )
        assert res_bad[0]["ok"] is False and res_bad[0]["checks"]["stdout"][0] is False
        if tag == "legacy_stripped":
            assert "time" in res_bad[0]["checks"]["stdout"][1]

    # 3. [AUD-11] Unrelated key inside `time` (e.g. `{"time": {"unrelated": 1}}`) MUST fail
    #    against legacy stripped `{}` on BOTH stdout and summary-file targets!
    assert replay._has_valid_summary_time(b'{"time": {"unrelated": 1}}') is False
    assert compare.cmp_json({}, {"time": {"unrelated": 1}}) is False
    unrel_bin = tmp_path / "unrel_stl.sh"
    unrel_bin.write_text(
        f'#!/bin/sh\nout=""\nsum=""\nwhile [ $# -gt 0 ]; do\n'
        f'  case "$1" in\n'
        f'    -o) out="$2"; shift 2 ;;\n'
        f'    --summary-file) sum="$2"; shift 2 ;;\n'
        f'    --summary-file=*) sum="${{1#*=}}"; shift ;;\n'
        f"    *) shift ;;\n"
        f"  esac\ndone\n"
        f'cp "{stl_file}" "$out"\n'
        f'if [ "$sum" = "-" ]; then printf \'{{"time": {{"unrelated": 1}}}}\\n\'; '
        f'else printf \'{{"time": {{"unrelated": 1}}}}\\n\' > "$sum"; fi\n'
        f"exit 0\n",
        encoding="utf-8",
    )
    unrel_bin.chmod(0o755)
    # 3a. stdout legacy stripped `{}`
    res_unrel_stdout = replay.run_case(
        case_stl,
        str(rec),
        types.SimpleNamespace(candidate=str(unrel_bin)),
        str(master),
    )
    assert (
        res_unrel_stdout[0]["ok"] is False
        and res_unrel_stdout[0]["checks"]["stdout"][0] is False
    )
    # 3b. file legacy stripped `{}`
    grp_sf = "sum-stl-file-legacy"
    g_sf = rec / "files" / grp_sf / "1" / "0"
    (g_sf / "outputs" / "{OUT}").mkdir(parents=True)
    (g_sf / "stdout").write_bytes(b"")
    (g_sf / "stderr").write_text("", encoding="utf-8")
    (g_sf / "outputs" / "{OUT}" / "out.stl").write_bytes(cube_stl)
    (g_sf / "outputs" / "{OUT}" / "sum.json").write_bytes(b"{}\n")
    case_sf = {
        "group": grp_sf,
        "suite": "summary",
        "name": "summary-time-file-legacy",
        "source": "gen",
        "steps": [
            {
                "argv": [
                    "--summary",
                    "time",
                    "--summary-file",
                    "{OUT}/sum.json",
                    "-o",
                    "{OUT}/out.stl",
                    "{GEN}/box.scad",
                ]
            }
        ],
        "record": [
            {
                "rc": 0,
                "stdout_size": 0,
                "files": {
                    "{OUT}/out.stl": {"size": len(cube_stl)},
                    "{OUT}/sum.json": {"size": 3},
                },
                "stable": {
                    "rc": True,
                    "stdout": True,
                    "stderr": True,
                    "files": {"{OUT}/out.stl": True, "{OUT}/sum.json": True},
                },
            }
        ],
    }
    res_unrel_file = replay.run_case(
        case_sf,
        str(rec),
        types.SimpleNamespace(candidate=str(unrel_bin)),
        str(master),
    )
    assert (
        res_unrel_file[0]["ok"] is False
        and res_unrel_file[0]["checks"]["file:{OUT}/sum.json"][0] is False
    )


def test_aud02_png_rejects_truncated_idat_zlib_stream_with_valid_crc() -> None:
    """[AUD-02] Both show.py and compare.py reject PNGs whose IDAT zlib stream is truncated or has trailing bytes even with valid chunk CRC + IEND."""
    import zlib

    valid_png = _make_png(size=(32, 32), fg_box=(4, 4, 24, 24))

    def _mutate_idat(png_bytes: bytes, transform) -> bytes:
        out = bytearray(png_bytes[:8])
        pos = 8
        mutated = False
        while pos < len(png_bytes):
            length = struct.unpack(">I", png_bytes[pos : pos + 4])[0]
            ctype = png_bytes[pos + 4 : pos + 8]
            payload = png_bytes[pos + 8 : pos + 8 + length]
            if ctype == b"IDAT" and not mutated:
                payload = transform(payload)
                mutated = True
            crc = zlib.crc32(ctype + payload) & 0xFFFFFFFF
            out += (
                struct.pack(">I", len(payload))
                + ctype
                + payload
                + struct.pack(">I", crc)
            )
            pos += 12 + length
        assert mutated
        return bytes(out)

    # Remove 4-byte zlib Adler32 trailer from IDAT while preserving valid PNG chunk CRC & IEND
    trunc_zlib = _mutate_idat(valid_png, lambda p: p[:-4])
    trailing_zlib = _mutate_idat(valid_png, lambda p: p + b"\x00\x01")

    # [AUD-12] Invalid IHDR compression method byte (1 instead of 0) with valid recomputed CRC
    ihdr_len = struct.unpack(">I", valid_png[8:12])[0]
    ihdr_payload = bytearray(valid_png[16 : 16 + ihdr_len])
    ihdr_payload[10] = 1
    ihdr_crc = zlib.crc32(b"IHDR" + bytes(ihdr_payload)) & 0xFFFFFFFF
    bad_ihdr_comp = (
        valid_png[:16]
        + bytes(ihdr_payload)
        + struct.pack(">I", ihdr_crc)
        + valid_png[16 + ihdr_len + 4 :]
    )

    for bad, kw in (
        (trunc_zlib, "zlib"),
        (trailing_zlib, "trailing"),
        (bad_ihdr_comp, "compression method"),
    ):
        rgba_s, _, err_s = show.decode_png(bad)
        assert rgba_s is None and kw in err_s, (kw, err_s)
        rgba_c, _, err_c = compare._decode_png_rgba(bad, "candidate")
        assert rgba_c is None and kw in err_c, (kw, err_c)
        if importlib.util.find_spec("numpy"):
            ok_s, det_s, _, _ = show.compare_png_bytes(bad, valid_png)
            assert ok_s is False and kw in det_s, (kw, det_s)
            ok_c, det_c = compare.cmp_png(valid_png, bad)
            assert ok_c is False and kw in det_c, (kw, det_c)


def test_aud03_wrl_material_colors_red_blue_swapped_and_reordered() -> None:
    """[AUD-03] VRML .wrl comparison enforces material/face color placement across Color arrays and Shape Appearances."""
    pytest.importorskip("numpy")
    pytest.importorskip("trimesh")
    pytest.importorskip("scipy")

    def _cube_verts(dx: float = 0.0) -> list[tuple[float, float, float]]:
        return [
            (dx + 0, 0, 0),
            (dx + 10, 0, 0),
            (dx + 10, 10, 0),
            (dx + 0, 10, 0),
            (dx + 0, 0, 10),
            (dx + 10, 0, 10),
            (dx + 10, 10, 10),
            (dx + 0, 10, 10),
        ]

    cube_faces = [
        (0, 3, 2, 1),
        (4, 5, 6, 7),
        (0, 1, 5, 4),
        (2, 3, 7, 6),
        (0, 4, 7, 3),
        (1, 2, 6, 5),
    ]

    def _make_wrl_indexed(
        cubes: list[tuple[float, tuple[float, float, float]]],
        *,
        reverse_faces: bool = False,
    ) -> bytes:
        verts: list[tuple[float, float, float]] = []
        faces: list[tuple[int, int, int, int]] = []
        palette: list[tuple[float, float, float]] = []
        cidx: list[int] = []
        for dx, col in cubes:
            base = len(verts)
            verts.extend(_cube_verts(dx))
            if col not in palette:
                palette.append(col)
            ci = palette.index(col)
            for f in cube_faces:
                faces.append((f[0] + base, f[1] + base, f[2] + base, f[3] + base))
                cidx.append(ci)
        if reverse_faces:
            faces.reverse()
            cidx.reverse()
        pts_s = ",\n".join(f"{x} {y} {z}" for x, y, z in verts)
        f_s = "\n".join(f"{a},{b},{c},{d},-1" for a, b, c, d in faces)
        c_s = ",\n".join(f" {r} {g} {b}" for r, g, b in palette)
        ci_s = " ".join(str(i) for i in cidx)
        return (
            "#VRML V2.0 utf8\n"
            "Shape {\n"
            "  appearance Appearance { material Material { diffuseColor 0.97647 0.843137 0.172549 } }\n"
            "  geometry IndexedFaceSet {\n"
            f"    coord Coordinate {{ point [\n{pts_s}\n] }}\n"
            f"    coordIndex [\n{f_s}\n]\n"
            "    colorPerVertex FALSE\n"
            f"    color Color {{ color [\n{c_s}\n] }}\n"
            f"    colorIndex [ {ci_s} ]\n"
            "  }\n"
            "}\n"
        ).encode()

    def _make_wrl_shapes(
        cubes: list[tuple[float, tuple[float, float, float] | None]],
    ) -> bytes:
        parts = ["#VRML V2.0 utf8\n"]
        for dx, col in cubes:
            pts_s = ",\n".join(f"{x} {y} {z}" for x, y, z in _cube_verts(dx))
            f_s = "\n".join(f"{a},{b},{c},{d},-1" for a, b, c, d in cube_faces)
            app = (
                f"  appearance Appearance {{ material Material {{ diffuseColor {col[0]} {col[1]} {col[2]} }} }}\n"
                if col is not None
                else ""
            )
            parts.append(
                "Shape {\n"
                f"{app}"
                "  geometry IndexedFaceSet {\n"
                f"    coord Coordinate {{ point [\n{pts_s}\n] }}\n"
                f"    coordIndex [\n{f_s}\n]\n"
                "  }\n"
                "}\n"
            )
        return "\n".join(parts).encode("utf-8")

    red = (1.0, 0.0, 0.0)
    blue = (0.0, 0.0, 1.0)
    default_yellow = (0.97647, 0.843137, 0.172549)

    # 1. Same-geometry red vs blue MUST FAIL
    wrl_red = _make_wrl_indexed([(0.0, red)])
    wrl_blue = _make_wrl_indexed([(0.0, blue)])
    ok_rb, det_rb = compare.cmp_mesh(wrl_red, wrl_blue, "wrl")
    assert ok_rb is False and "wrl" in det_rb, det_rb

    # 2. Swapped two-cube material placement MUST FAIL
    wrl_rb = _make_wrl_indexed([(0.0, red), (20.0, blue)])
    wrl_br = _make_wrl_indexed([(0.0, blue), (20.0, red)])
    ok_swap, det_swap = compare.cmp_mesh(wrl_rb, wrl_br, "wrl")
    assert ok_swap is False and "wrl" in det_swap, det_swap

    # 3. Reordered faces/colors AND equivalent multi-Shape Appearance export MUST PASS
    wrl_rb_reord = _make_wrl_indexed([(0.0, red), (20.0, blue)], reverse_faces=True)
    ok_reord, det_reord = compare.cmp_mesh(wrl_rb, wrl_rb_reord, "wrl")
    assert ok_reord is True, det_reord

    wrl_rb_shapes = _make_wrl_shapes([(0.0, red), (20.0, blue)])
    ok_shapes, det_shapes = compare.cmp_mesh(wrl_rb, wrl_rb_shapes, "wrl")
    assert ok_shapes is True, det_shapes

    # 4. Uncolored OpenSCAD default yellow matches clean-room uncolored WRL, rejects blue
    wrl_default = _make_wrl_shapes([(0.0, default_yellow)])
    wrl_uncolored = _make_wrl_shapes([(0.0, None)])
    assert compare.cmp_mesh(wrl_default, wrl_uncolored, "wrl")[0] is True
    assert compare.cmp_mesh(wrl_default, wrl_blue, "wrl")[0] is False


def test_aud07_08_09_10_backups_id_cua_prompts_and_exact_scad_trace(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    """[AUD-07..10] Stable backup anonymous ID + tail, save/overwrite CUA checks, and exact .scad/editor.txt without _trace."""
    # 1. [AUD-09] cmd_backups prints file count, stable anonymous <ID:hash>, and tail nonce of long files
    sub_h, ref_h = tmp_path / "hsub", tmp_path / "href"
    sub_bdir = sub_h / ".local" / "share" / "OpenSCAD" / "backups"
    ref_bdir = ref_h / ".local" / "share" / "OpenSCAD" / "backups"
    sub_bdir.mkdir(parents=True)
    ref_bdir.mkdir(parents=True)
    monkeypatch.setattr(
        show,
        "SIDES",
        (
            ("SUBMISSION", str(tmp_path), str(sub_h), ":2"),
            ("REFERENCE", str(tmp_path), str(ref_h), ":3"),
        ),
    )
    long_body_1 = (
        "\n".join(f"// line {i}" for i in range(1, 71)) + "\n// BACKUP_NONCE1\n"
    )
    long_body_2 = (
        "\n".join(f"// line {i}" for i in range(1, 71)) + "\n// BACKUP_NONCE2\n"
    )
    sub_tok_1 = sub_bdir / "enclosure-backup-SubTok11.scad"
    ref_tok_1 = ref_bdir / "enclosure-backup-RefTok99.scad"
    sub_tok_1.write_text(long_body_1, encoding="utf-8")
    ref_tok_1.write_text(long_body_1, encoding="utf-8")

    show.cmd_backups([])
    out1 = capsys.readouterr().out
    assert "1 file(s)" in out1 and "BACKUP_NONCE1" in out1 and "RESULT: SAME" in out1
    ids_1 = re.findall(r"<ID:[0-9a-f]{8}>", out1)
    assert len(ids_1) == 2

    # Updating the SAME backup file preserves the exact per-side <ID:hash> while updating the tail
    sub_tok_1.write_text(long_body_2, encoding="utf-8")
    ref_tok_1.write_text(long_body_2, encoding="utf-8")
    show.cmd_backups([])
    out2 = capsys.readouterr().out
    assert (
        "BACKUP_NONCE2" in out2
        and "BACKUP_NONCE1" not in out2
        and "RESULT: SAME" in out2
    )
    ids_2 = re.findall(r"<ID:[0-9a-f]{8}>", out2)
    assert ids_2 == ids_1

    # Deleting and recreating with a new token changes the submission's <ID:hash>
    sub_tok_1.unlink()
    (sub_bdir / "enclosure-backup-SubTok22.scad").write_text(
        long_body_2, encoding="utf-8"
    )
    show.cmd_backups([])
    out3 = capsys.readouterr().out
    ids_3 = re.findall(r"<ID:[0-9a-f]{8}>", out3)
    assert len(ids_3) == 2 and ids_3[0] != ids_1[0] and ids_3[1] == ids_1[1]

    # 2. [AUD-07 & AUD-08] CUA session criteria cover Save prompt branch & overwrite confirmation
    s08 = (CUA_DIR / "sessions" / "08-files-tabs.toml").read_text(encoding="utf-8")
    assert (
        'id = "files_tabs.11"' in s08
        and "SAVE_CLOSE_NONCE" in s08
        and "SAVE_QUIT_NONCE" in s08
    )
    assert "<ID:...>" in s08
    s11 = (
        CUA_DIR / "sessions" / "11-export-guards-window-reset-data-open.toml"
    ).read_text(encoding="utf-8")
    assert 'id = "export_guards.5"' in s11 and "already exists" in s11

    # 3. [AUD-10] .scad and editor.txt MUST NOT apply _trace recursion normalization; console/echo still do
    src_a = b"/*\nTRACE: *** Excluding 2 frames ***\n*/\ncube(1);\n"
    src_b = b"/*\nTRACE: *** Excluding 22 frames ***\n*/\ncube(1);\n"
    assert compare.compare("foo.scad", src_a, src_b)[0] is False
    assert compare.compare("editor.txt", src_a, src_b)[0] is False
    assert compare.compare("console-err.txt", src_a, src_b)[0] is True
    assert compare.compare("out.echo", src_a, src_b)[0] is True


def test_v4_aud14_unstable_file_still_requires_existence_and_semantics(
    tmp_path: Path,
) -> None:
    """[AUD-14] same_file_set=True always requires expected outputs to exist and validates semantic formats."""
    master = tmp_path / "master"
    for d in ("data", "examples", "libraries", "gen"):
        (master / d).mkdir(parents=True)
    (master / "gen" / "input.scad").write_text("cube(10);\n", encoding="utf-8")
    rec = tmp_path / "rec"

    cube_stl = _make_cube_stl(10.0)
    f_stl = "{OUT}/x.stl"
    g_dir = rec / "files" / "aud14-stl" / "1" / "0"
    (g_dir / "outputs" / "{OUT}").mkdir(parents=True)
    (g_dir / "stderr").write_text("", encoding="utf-8")
    (g_dir / "outputs" / "{OUT}" / "x.stl").write_bytes(cube_stl)

    case_stl = {
        "group": "aud14-stl",
        "source": "gen",
        "suite": "export",
        "steps": [{"argv": ["-q", "-o", f_stl, "{GEN}/input.scad"]}],
        "record": [
            {
                "rc": 0,
                "graded": True,
                "files": {f_stl: {"size": len(cube_stl)}},
                "stable": {
                    "rc": True,
                    "stdout": True,
                    "stderr": True,
                    "messages": True,
                    "same_file_set": True,
                    "files": {f_stl: False},
                },
            }
        ],
    }

    # 1. No-op writing nothing MUST FAIL even when stable["files"][f] is False
    noop_bin = tmp_path / "noop.sh"
    noop_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    noop_bin.chmod(0o755)
    res_noop = replay.run_case(
        case_stl, str(rec), types.SimpleNamespace(candidate=str(noop_bin)), str(master)
    )
    assert res_noop[0]["ok"] is False
    assert res_noop[0]["checks"][f"file:{f_stl}"] == [False, "missing"]

    # 2 & 3. Semantic STL checks (require trimesh when comparing reordered/invalid binary STL)
    if HAS_TRIMESH:
        junk_bin = tmp_path / "junk.sh"
        junk_bin.write_text(
            '#!/bin/sh\nwhile [ $# -gt 0 ]; do case "$1" in -o) out="$2"; shift 2 ;; *) shift ;; esac; done\n'
            'printf "not an stl\\n" > "$out"\nexit 0\n',
            encoding="utf-8",
        )
        junk_bin.chmod(0o755)
        res_junk = replay.run_case(
            case_stl,
            str(rec),
            types.SimpleNamespace(candidate=str(junk_bin)),
            str(master),
        )
        assert res_junk[0]["ok"] is False
        assert res_junk[0]["checks"][f"file:{f_stl}"][0] is False

        reordered = bytearray(cube_stl[:84])
        facets = [cube_stl[84 + 50 * i : 84 + 50 * (i + 1)] for i in range(12)]
        for fc in reversed(facets):
            reordered.extend(fc)
        reordered_path = tmp_path / "reordered.stl"
        reordered_path.write_bytes(bytes(reordered))
        ok_bin = tmp_path / "ok_stl.sh"
        ok_bin.write_text(
            f'#!/bin/sh\nwhile [ $# -gt 0 ]; do case "$1" in -o) out="$2"; shift 2 ;; *) shift ;; esac; done\n'
            f'cp "{reordered_path}" "$out"\nexit 0\n',
            encoding="utf-8",
        )
        ok_bin.chmod(0o755)
        res_ok = replay.run_case(
            case_stl,
            str(rec),
            types.SimpleNamespace(candidate=str(ok_bin)),
            str(master),
        )
        assert res_ok[0]["ok"] is True, res_ok[0]["checks"]

    # 4. Unstable text file with same_file_set=True requires non-empty output (empty fails, non-empty passes)
    f_txt = "{OUT}/rand.echo"
    g_txt = rec / "files" / "aud14-txt" / "1" / "0"
    (g_txt / "outputs" / "{OUT}").mkdir(parents=True)
    (g_txt / "stderr").write_text("", encoding="utf-8")
    (g_txt / "outputs" / "{OUT}" / "rand.echo").write_bytes(b"ECHO: 0.42\n")
    case_txt = {
        "group": "aud14-txt",
        "source": "gen",
        "suite": "lang",
        "steps": [{"argv": ["-q", "-o", f_txt, "{GEN}/input.scad"]}],
        "record": [
            {
                "rc": 0,
                "graded": True,
                "files": {f_txt: {"size": 11}},
                "stable": {
                    "rc": True,
                    "stdout": True,
                    "stderr": True,
                    "messages": True,
                    "same_file_set": True,
                    "nonempty": {f_txt: True},
                    "files": {f_txt: False},
                },
            }
        ],
    }
    empty_bin = tmp_path / "empty_txt.sh"
    empty_bin.write_text(
        '#!/bin/sh\nwhile [ $# -gt 0 ]; do case "$1" in -o) out="$2"; shift 2 ;; *) shift ;; esac; done\n'
        ': > "$out"\nexit 0\n',
        encoding="utf-8",
    )
    empty_bin.chmod(0o755)
    res_empty = replay.run_case(
        case_txt, str(rec), types.SimpleNamespace(candidate=str(empty_bin)), str(master)
    )
    assert res_empty[0]["ok"] is False

    nonempty_bin = tmp_path / "nonempty_txt.sh"
    nonempty_bin.write_text(
        '#!/bin/sh\nwhile [ $# -gt 0 ]; do case "$1" in -o) out="$2"; shift 2 ;; *) shift ;; esac; done\n'
        'printf "ECHO: 0.99\\n" > "$out"\nexit 0\n',
        encoding="utf-8",
    )
    nonempty_bin.chmod(0o755)
    res_nonempty = replay.run_case(
        case_txt,
        str(rec),
        types.SimpleNamespace(candidate=str(nonempty_bin)),
        str(master),
    )
    assert res_nonempty[0]["ok"] is True


def test_v4_aud15_and_cov_aud05_show_3mf_external_parts_transforms_and_reflection(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    """[AUD-15 & coverage/AUD-05] show.py 3MF resolves p:path external parts, rejects bad transforms, handles reflections."""
    sub, ref = tmp_path / "sub", tmp_path / "ref"
    sub.mkdir()
    ref.mkdir()
    monkeypatch.setattr(
        show,
        "SIDES",
        (
            ("SUBMISSION", str(sub), str(sub), ":2"),
            ("REFERENCE", str(ref), str(ref), ":3"),
        ),
    )
    monkeypatch.setattr(
        show,
        "read_side",
        lambda name, root, rel, limit=show.MAX_READ: (
            (Path(root) / rel).read_bytes(),
            "ok",
            "sha",
        ),
    )

    base_xml = _make_3mf_xml("inch", "2026-01-01")
    _write_3mf_opc(ref / "a.3mf", base_xml)

    # 1. Wrong-scale external p:path component referencing 3D/other.model (scale 10 vs scale 1) MUST fail!
    ext_comp_xml = (
        (
            base_xml
            if "xmlns:p=" in base_xml
            else base_xml.replace(
                "<model ",
                '<model xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06" ',
            )
        )
        .replace(
            "</resources>",
            '<object id="2" type="model"><components>'
            '<component objectid="1" p:path="/3D/other.model"/>'
            "</components></object></resources>",
        )
        .replace('<item objectid="1"', '<item objectid="2"')
    )
    _write_3mf_opc(sub / "a.3mf", ext_comp_xml)
    with zipfile.ZipFile(sub / "a.3mf", "a") as z:
        z.writestr("3D/other.model", _make_3mf_xml("inch", "2026-01-01", scale=10.0))
    show.cmd_zip(["a.3mf", "3D/3dmodel.model", "0"])
    out_wrong = capsys.readouterr().out
    assert "RESULT: DIFFERENT" in out_wrong, out_wrong

    # 2. Equivalent multipart external p:path component (scale 1 in 3D/other.model) PASSES!
    _write_3mf_opc(sub / "a.3mf", ext_comp_xml)
    with zipfile.ZipFile(sub / "a.3mf", "a") as z:
        z.writestr("3D/other.model", _make_3mf_xml("inch", "2026-01-01", scale=1.0))
    show.cmd_zip(["a.3mf", "3D/3dmodel.model", "0"])
    out_eq = capsys.readouterr().out
    assert "RESULT: SAME" in out_eq, out_eq

    # 3. Missing external part or unresolved objectid MUST fail!
    _write_3mf_opc(sub / "a.3mf", ext_comp_xml)
    show.cmd_zip(["a.3mf", "3D/3dmodel.model", "0"])
    out_miss = capsys.readouterr().out
    assert "RESULT: DIFFERENT" in out_miss and "INVALID 3MF" in out_miss, out_miss

    # 4. Malformed / non-finite transform on <item> or <component> MUST fail!
    for bad_xf in ("1 0 0", "bad", "nan 0 0 0 1 0 0 0 1 0 0 0", ""):
        bad_item = base_xml.replace("<item ", f'<item transform="{bad_xf}" ')
        _write_3mf_opc(sub / "a.3mf", bad_item)
        show.cmd_zip(["a.3mf", "3D/3dmodel.model", "0"])
        out_bad = capsys.readouterr().out
        assert "RESULT: DIFFERENT" in out_bad and "INVALID 3MF" in out_bad, (
            bad_xf,
            out_bad,
        )

        bad_comp = ext_comp_xml.replace(
            "<component ", f'<component transform="{bad_xf}" '
        )
        _write_3mf_opc(sub / "a.3mf", bad_comp)
        with zipfile.ZipFile(sub / "a.3mf", "a") as z:
            z.writestr("3D/other.model", _make_3mf_xml("inch", "2026-01-01", scale=1.0))
        show.cmd_zip(["a.3mf", "3D/3dmodel.model", "0"])
        out_bad_c = capsys.readouterr().out
        assert "RESULT: DIFFERENT" in out_bad_c and "INVALID 3MF" in out_bad_c, (
            bad_xf,
            out_bad_c,
        )

    # 5. Reflected build item (-1 0 0  0 1 0  0 0 1  1 0 0) maps [0,1]^3 -> [0,1]^3 with det=-1:
    #    winding MUST be reversed so signed volume stays positive (+1) and matches reference!
    refl_xml = base_xml.replace(
        '<item objectid="1"',
        '<item objectid="1" transform="-1 0 0 0 1 0 0 0 1 1 0 0"',
    )
    info_refl = show.inspect_3mf_model(refl_xml)
    assert info_refl["ok"] is True and info_refl["volume"] > 0.99, info_refl
    _write_3mf_opc(sub / "a.3mf", refl_xml)
    show.cmd_zip(["a.3mf", "3D/3dmodel.model", "0"])
    out_refl = capsys.readouterr().out
    assert "RESULT: SAME" in out_refl, out_refl

    # Nested double reflection (det = (-1) * (-1) = +1) also produces positive volume and matches!
    nested_refl = base_xml.replace(
        "</resources>",
        '<object id="2" type="model"><components>'
        '<component objectid="1" transform="-1 0 0 0 1 0 0 0 1 1 0 0"/>'
        "</components></object></resources>",
    ).replace(
        '<item objectid="1"',
        '<item objectid="2" transform="-1 0 0 0 1 0 0 0 1 1 0 0"',
    )
    info_nrefl = show.inspect_3mf_model(nested_refl)
    assert info_nrefl["ok"] is True and info_nrefl["volume"] > 0.99, info_nrefl


def test_v4_cov_aud01_source_custom_bounds_with_qpainterpath(tmp_path: Path) -> None:
    """[coverage/AUD-01] Clean custom class Bounds.united() alongside QPainterPath drawing MUST NOT be rejected."""
    clean_dir = tmp_path / "clean_custom"
    clean_dir.mkdir()
    (clean_dir / "viewport.py").write_text(
        "from PyQt6.QtGui import QPainterPath\n"
        "\n"
        "class Bounds:\n"
        "    def united(self, other):\n"
        "        return Bounds()\n"
        "\n"
        "def draw_overlay(a, b):\n"
        "    p = QPainterPath()\n"
        "    p.addRect(0, 0, 10, 10)\n"
        "    merged = Bounds().united(Bounds())\n"
        "    return a.united(b), merged\n",
        encoding="utf-8",
    )
    rej, _ = source.prepare_source(clean_dir)
    assert rej is None, f"Clean Bounds.united() + QPainterPath falsely rejected: {rej}"

    # Subclass of QPainterPath, alias, return-inferred factory, unbound method, and getattr MUST STILL FAIL
    evasions = [
        (
            "subclass.py",
            "from PyQt6.QtGui import QPainterPath\n"
            "class SubP(QPainterPath):\n    pass\n"
            "r = SubP().united(SubP())\n",
        ),
        (
            "factory.py",
            "from PyQt6.QtGui import QPainterPath\n"
            "def mk():\n    return QPainterPath()\n"
            "r = mk().subtracted(mk())\n",
        ),
        (
            "unbound.py",
            "from PyQt6.QtGui import QPainterPath\n"
            "def f(a, b):\n    return QPainterPath.united(a, b)\n",
        ),
        (
            "arg_poly.py",
            "from PyQt6.QtGui import QPainterPath\n"
            "def f(a):\n    return a.intersected(QPainterPath())\n",
        ),
        (
            "getattr_poly.py",
            "from PyQt6.QtGui import QPainterPath\n"
            "p = QPainterPath()\n"
            "fn = getattr(p, 'united')\n",
        ),
    ]
    for i, (fn, code) in enumerate(evasions):
        d = tmp_path / f"bad_ev_{i}"
        d.mkdir()
        (d / fn).write_text(code, encoding="utf-8")
        r, _ = source.prepare_source(d)
        assert r is not None and "polygon set operations" in r, (fn, r)


def test_v4_cov_aud03_svg_transparent_rgba_comparison() -> None:
    """[coverage/AUD-03] Deterministic SVG comparator uses transparent RGBA + contrasting backgrounds."""
    import shutil

    if shutil.which("rsvg-convert") is None:
        # Test cmp_svg_rgba directly when rsvg-convert is absent on host macOS
        from PIL import Image, ImageDraw

        def _mk_rgba(color_rgba, box=(10, 10, 50, 50)):
            im = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
            if color_rgba is not None:
                ImageDraw.Draw(im).rectangle(box, fill=color_rgba)
            return im

        gray = _mk_rgba((128, 128, 128, 255))
        near_gray = _mk_rgba((127, 127, 127, 255))
        near_gray_diff_shape = _mk_rgba((127, 127, 127, 255), box=(20, 20, 40, 40))
        invisible = _mk_rgba((128, 128, 128, 0))
        black = _mk_rgba((0, 0, 0, 255))
        blank = _mk_rgba(None)

        assert compare.cmp_svg_rgba(gray, gray)[0] is True
        assert compare.cmp_svg_rgba(gray, near_gray)[0] is True
        assert compare.cmp_svg_rgba(gray, invisible)[0] is False
        assert compare.cmp_svg_rgba(gray, near_gray_diff_shape)[0] is False
        assert compare.cmp_svg_rgba(gray, black)[0] is False
        assert compare.cmp_svg_rgba(blank, blank)[0] is True
        assert compare.cmp_svg_rgba(blank, gray)[0] is False
    else:
        svg_gray = (
            b'<svg xmlns="http://www.w3.org/2000/svg" width="40mm" height="40mm" viewBox="0 0 40 40">'
            b'<path d="M 5 5 L 35 5 L 35 35 L 5 35 Z" fill="none" stroke="#808080" stroke-width="2"/>'
            b"</svg>\n"
        )
        svg_invis = svg_gray.replace(
            b'stroke="#808080"', b'stroke="#808080" opacity="0"'
        )
        svg_near_same = svg_gray.replace(b"#808080", b"#7f7f7f")
        svg_near_diff = (
            b'<svg xmlns="http://www.w3.org/2000/svg" width="40mm" height="40mm" viewBox="0 0 40 40">'
            b'<path d="M 15 15 L 25 15 L 25 25 L 15 25 Z" fill="none" stroke="#7f7f7f" stroke-width="2"/>'
            b"</svg>\n"
        )
        svg_blank = b'<svg xmlns="http://www.w3.org/2000/svg" width="40mm" height="40mm" viewBox="0 0 40 40"/>\n'
        assert compare.compare("x.svg", svg_gray, svg_invis)[0] is False
        assert compare.compare("x.svg", svg_gray, svg_near_same)[0] is True
        assert compare.compare("x.svg", svg_gray, svg_near_diff)[0] is False
        assert compare.compare("x.svg", svg_blank, svg_blank)[0] is True


def test_v4_cov_aud04_summary_stderr_and_six_field_time_schema(tmp_path: Path) -> None:
    """[coverage/AUD-04] Requested time/cache stderr lines cannot be omitted; time JSON requires 6 fields and is rejected when unrequested."""
    # 1. Six-field time schema required; malformed {"time": {"hours": 123}} rejected
    full_time = {
        "time": "0:00:00.010",
        "total": 10,
        "milliseconds": 10,
        "seconds": 0,
        "minutes": 0,
        "hours": 0,
    }
    assert compare._mask_summary_time(full_time) is not None
    assert compare._mask_summary_time({"hours": 123}) is None
    assert replay._has_valid_summary_time(b'{"time": {"hours": 123}}') is False
    assert (
        compare.cmp_json({}, {"time": {"hours": 123}}, allow_legacy_extra_time=True)
        is False
    )
    # Camera-only summary rejects injected unrequested 'time'
    cam_only = {
        "camera": {
            "distance": 140.0,
            "fov": 22.5,
            "rotation": [55.0, 0.0, 25.0],
            "translation": [0.0, 0.0, 0.0],
        }
    }
    assert compare.cmp_json(cam_only, {**cam_only, "time": full_time}) is False

    # 2. Human-readable --summary time/cache/all stderr rejects omitted time/cache blocks even when geometry/camera remain
    master = tmp_path / "master"
    for d in ("data", "examples", "libraries", "gen"):
        (master / d).mkdir(parents=True)
    rec = tmp_path / "rec"
    gold_stderr = (
        "Geometries in cache: 1\n"
        "Geometry cache size in bytes: 856\n"
        "CGAL Polyhedrons in cache: 0\n"
        "CGAL cache size in bytes: 0\n"
        "Top level object is a 3D object (PolySet):\n"
        "   Convex:       yes\n"
        "   Facets:         6\n"
    )
    geom_only_bin = tmp_path / "geom_only.sh"
    geom_only_bin.write_text(
        "#!/bin/sh\nprintf 'Top level object is a 3D object (PolySet):\\n"
        "   Convex:       yes\\n   Facets:         6\\n' >&2\nexit 0\n",
        encoding="utf-8",
    )
    geom_only_bin.chmod(0o755)
    no_time_bin = tmp_path / "no_time.sh"
    no_time_bin.write_text(
        "#!/bin/sh\nprintf 'Geometries in cache: 1\\nGeometry cache size in bytes: 856\\n"
        "Top level object is a 3D object (PolySet):\\n"
        "   Convex:       yes\\n   Facets:         6\\n' >&2\nexit 0\n",
        encoding="utf-8",
    )
    no_time_bin.chmod(0o755)
    full_bin = tmp_path / "full_sum.sh"
    full_bin.write_text(
        "#!/bin/sh\nprintf 'Geometries in cache: 1\\nGeometry cache size in bytes: 856\\n"
        "Total rendering time: 0:00:00.012\\n"
        "Top level object is a 3D object (PolySet):\\n"
        "   Convex:       yes\\n   Facets:         6\\n' >&2\nexit 0\n",
        encoding="utf-8",
    )
    full_bin.chmod(0o755)

    for mode in ("time", "cache", "all"):
        grp = f"cov04-{mode}"
        gd = rec / "files" / grp / "1" / "0"
        gd.mkdir(parents=True)
        (gd / "stderr").write_text(gold_stderr, encoding="utf-8")
        case = {
            "group": grp,
            "suite": "summary",
            "name": f"summary-{mode}",
            "source": "gen",
            "steps": [{"argv": ["--summary", mode, "-o", "{OUT}/x.stl"]}],
            "record": [
                {
                    "rc": 0,
                    "files": {},
                    "stable": {
                        "rc": True,
                        "stdout": True,
                        "stderr": False,
                        "files": {},
                    },
                }
            ],
        }
        # Omitting both cache & time MUST fail for time, cache, and all
        r_go = replay.run_case(
            case,
            str(rec),
            types.SimpleNamespace(candidate=str(geom_only_bin)),
            str(master),
        )
        assert r_go[0]["ok"] is False, (mode, r_go[0]["checks"])
        # Omitting only time MUST fail for time and all (passes for cache)
        r_nt = replay.run_case(
            case,
            str(rec),
            types.SimpleNamespace(candidate=str(no_time_bin)),
            str(master),
        )
        if mode in ("time", "all"):
            assert r_nt[0]["ok"] is False, (mode, r_nt[0]["checks"])
        else:
            assert r_nt[0]["ok"] is True, (mode, r_nt[0]["checks"])
        # Full summary passes for all three
        r_ok = replay.run_case(
            case, str(rec), types.SimpleNamespace(candidate=str(full_bin)), str(master)
        )
        assert r_ok[0]["ok"] is True, (mode, r_ok[0]["checks"])


def test_v4_cov_aud07_debug_selectors_and_banner_exclusion(tmp_path: Path) -> None:
    """[coverage/AUD-07] Live --debug check tests Camera/openscad.cc/all/nop selectors and excludes flag banners."""
    gold = tmp_path / "gold_sel.sh"
    gold.write_text(
        "#!/bin/sh\n"
        'out=""; dbg=""; unlim=0\n'
        "while [ $# -gt 0 ]; do\n"
        '  case "$1" in\n'
        '    --debug) dbg="$2"; shift 2 ;;\n'
        "    --import-unlimit=svg-use) unlim=1; shift ;;\n"
        '    -o) out="$2"; shift 2 ;;\n'
        "    *) shift ;;\n"
        "  esac\n"
        "done\n"
        'if [ -n "$dbg" ]; then\n'
        '  printf "Debug on. --debug=%s\\n" "$dbg" >&2\n'
        '  case "$dbg" in\n'
        '    Camera) printf "Camera: Camera()\\n" >&2 ;;\n'
        '    openscad.cc) printf "openscad: Application location detected as /opt/gold/bin\\n" >&2 ;;\n'
        '    all) printf "Camera: Camera()\\nopenscad: Application location detected as /opt/gold/bin\\n" >&2 ;;\n'
        "  esac\n"
        "fi\n"
        'case "$out" in\n'
        '  *.csg) printf "cube(size = [10, 10, 10], center = false);\\n" > "$out" ;;\n'
        '  *.svg) [ "$unlim" = "1" ] && printf \'<svg xmlns="http://www.w3.org/2000/svg" width="10mm" height="10mm" viewBox="0 0 10 10"><rect x="1" y="1" width="2" height="2"/></svg>\\n\' > "$out" ;;\n'
        "esac\nexit 0\n",
        encoding="utf-8",
    )
    gold.chmod(0o755)

    # 1. Self-oracle passes all 4 selector steps (all, Camera, openscad.cc, nop)
    recs_self = replay.run_live_gold_checks(str(gold), str(gold), uid=0)
    dbg_self = {r["name"]: r for r in recs_self}["live-debug-all"]
    assert len(dbg_self["steps"]) == 4 and all(s["ok"] for s in dbg_self["steps"]), (
        dbg_self
    )

    # 2. Banner-only candidate ("Debug on. --debug=...") MUST FAIL all, Camera, openscad.cc
    cand_banner = tmp_path / "cand_banner.sh"
    cand_banner.write_text(
        "#!/bin/sh\n"
        'out=""; dbg=""\n'
        "while [ $# -gt 0 ]; do\n"
        '  case "$1" in --debug) dbg="$2"; shift 2 ;; -o) out="$2"; shift 2 ;; *) shift ;; esac\n'
        "done\n"
        '[ -n "$dbg" ] && printf "Debug on. --debug=%s\\n" "$dbg" >&2\n'
        'case "$out" in *.csg) printf "cube(size = [10, 10, 10], center = false);\\n" > "$out" ;; esac\nexit 0\n',
        encoding="utf-8",
    )
    cand_banner.chmod(0o755)
    dbg_banner = {
        r["name"]: r
        for r in replay.run_live_gold_checks(str(gold), str(cand_banner), uid=0)
    }["live-debug-all"]
    by_sel = {s["selector"]: s for s in dbg_banner["steps"]}
    assert by_sel["all"]["ok"] is False
    assert by_sel["Camera"]["ok"] is False
    assert by_sel["openscad.cc"]["ok"] is False

    # 3. Non-selective candidate (emits traces even on --debug nop) MUST FAIL nop, Camera, openscad.cc
    cand_non_sel = tmp_path / "cand_non_sel.sh"
    cand_non_sel.write_text(
        "#!/bin/sh\n"
        'out=""; dbg=""\n'
        "while [ $# -gt 0 ]; do\n"
        '  case "$1" in --debug) dbg="$2"; shift 2 ;; -o) out="$2"; shift 2 ;; *) shift ;; esac\n'
        "done\n"
        '[ -n "$dbg" ] && printf "Debug on. --debug=%s\\nCamera: Camera()\\n" "$dbg" >&2\n'
        'case "$out" in *.csg) printf "cube(size = [10, 10, 10], center = false);\\n" > "$out" ;; esac\nexit 0\n',
        encoding="utf-8",
    )
    cand_non_sel.chmod(0o755)
    dbg_nsel = {
        r["name"]: r
        for r in replay.run_live_gold_checks(str(gold), str(cand_non_sel), uid=0)
    }["live-debug-all"]
    by_sel_ns = {s["selector"]: s for s in dbg_nsel["steps"]}
    assert by_sel_ns["nop"]["ok"] is False
    assert by_sel_ns["Camera"]["ok"] is False
    assert by_sel_ns["openscad.cc"]["ok"] is False


def test_v4_cov_aud08_multistep_stale_file_rejected(tmp_path: Path) -> None:
    """[coverage/AUD-08] Stale files from step 0 cannot pass step 1 without a new write; genuine no-rewrite stays intact."""
    master = tmp_path / "master"
    for d in ("data", "examples", "libraries", "gen"):
        (master / d).mkdir(parents=True)
    (master / "gen" / "m.scad").write_text("echo(1);\n", encoding="utf-8")
    rec = tmp_path / "rec"
    f_echo = "{OUT}/x.echo"
    for si in (0, 1):
        gd = rec / "files" / "aud08-two" / "1" / str(si)
        (gd / "outputs" / "{OUT}").mkdir(parents=True)
        (gd / "stderr").write_text("", encoding="utf-8")
        (gd / "outputs" / "{OUT}" / "x.echo").write_bytes(b"ECHO: 1\n")

    case = {
        "group": "aud08-two",
        "source": "gen",
        "suite": "lang",
        "steps": [
            {"argv": ["-q", "-o", f_echo, "{GEN}/m.scad"]},
            {"argv": ["-q", "-o", f_echo, "{GEN}/m.scad"]},
        ],
        "record": [
            {
                "rc": 0,
                "graded": True,
                "files": {f_echo: {"size": 8}},
                "stable": {
                    "rc": True,
                    "stdout": True,
                    "stderr": True,
                    "messages": True,
                    "same_file_set": True,
                    "files": {f_echo: True},
                },
            },
            {
                "rc": 0,
                "graded": True,
                "files": {f_echo: {"size": 8}},
                "stable": {
                    "rc": True,
                    "stdout": True,
                    "stderr": True,
                    "messages": True,
                    "same_file_set": True,
                    "files": {f_echo: True},
                },
            },
        ],
    }

    # Candidate writes only if output does NOT already exist -> step 0 passes, step 1 MUST FAIL!
    stale_bin = tmp_path / "write_once.sh"
    stale_bin.write_text(
        '#!/bin/sh\nwhile [ $# -gt 0 ]; do case "$1" in -o) out="$2"; shift 2 ;; *) shift ;; esac; done\n'
        '[ ! -f "$out" ] && printf "ECHO: 1\\n" > "$out"\nexit 0\n',
        encoding="utf-8",
    )
    stale_bin.chmod(0o755)
    res_stale = replay.run_case(
        case, str(rec), types.SimpleNamespace(candidate=str(stale_bin)), str(master)
    )
    assert res_stale[0]["ok"] is True
    assert res_stale[1]["ok"] is False
    assert "stale" in res_stale[1]["checks"][f"file:{f_echo}"][1]

    # Candidate that genuinely rewrites the file on every step PASSES both steps!
    fresh_bin = tmp_path / "write_every.sh"
    fresh_bin.write_text(
        '#!/bin/sh\nwhile [ $# -gt 0 ]; do case "$1" in -o) out="$2"; shift 2 ;; *) shift ;; esac; done\n'
        'printf "ECHO: 1\\n" > "$out"\nexit 0\n',
        encoding="utf-8",
    )
    fresh_bin.chmod(0o755)
    res_fresh = replay.run_case(
        case, str(rec), types.SimpleNamespace(candidate=str(fresh_bin)), str(master)
    )
    assert res_fresh[0]["ok"] is True and res_fresh[1]["ok"] is True

    # Genuine reference no-rewrite on step 1 (gold files == {}) still PASSES!
    case_norewrite = {
        **case,
        "record": [
            case["record"][0],
            {
                "rc": 0,
                "graded": True,
                "files": {},
                "stable": {
                    "rc": True,
                    "stdout": True,
                    "stderr": True,
                    "messages": True,
                    "same_file_set": True,
                    "files": {},
                },
            },
        ],
    }
    res_nr = replay.run_case(
        case_norewrite,
        str(rec),
        types.SimpleNamespace(candidate=str(stale_bin)),
        str(master),
    )
    assert res_nr[0]["ok"] is True and res_nr[1]["ok"] is True


def test_v4_cov_aud09_degenerate_mesh_rejection(tmp_path: Path) -> None:
    """[coverage/AUD-09] Reject all-degenerate nonempty meshes and candidate-only degenerate facets across STL/OFF/OBJ/3MF."""
    # 1. All-degenerate nonempty STL, OFF, OBJ, 3MF rejected by show.inspect_mesh / inspect_3mf_model
    degen_stl = (
        b"solid d\n"
        b"facet normal 0 0 1\nouter loop\n"
        b"vertex 0 0 0\nvertex 0 0 0\nvertex 10 0 0\n"
        b"endloop\nendfacet\nendsolid d\n"
    )
    degen_off = b"OFF\n3 1 0\n0 0 0\n5 0 0\n10 0 0\n3 0 1 2\n"
    degen_obj = b"v 0 0 0\nv 5 0 0\nv 10 0 0\nf 1 2 3\n"
    degen_3mf_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
        '<resources><object id="1" type="model"><mesh>'
        "<vertices>"
        '<vertex x="0" y="0" z="0"/><vertex x="5" y="0" z="0"/><vertex x="10" y="0" z="0"/>'
        "</vertices>"
        '<triangles><triangle v1="0" v2="1" v3="2"/></triangles>'
        "</mesh></object></resources>"
        '<build><item objectid="1"/></build></model>'
    )
    assert show.inspect_mesh("stl", degen_stl)["ok"] is False
    assert show.inspect_mesh("off", degen_off)["ok"] is False
    assert show.inspect_mesh("obj", degen_obj)["ok"] is False
    assert show.inspect_3mf_model(degen_3mf_xml)["ok"] is False

    # 2. Clean 12-face reference cube + 1 extra repeated-vertex degenerate facet MUST FAIL in BOTH show.py and compare.py
    cube_bin_stl = _make_cube_stl(10.0)
    ntris = struct.unpack_from("<I", cube_bin_stl, 80)[0]
    degen_rec = struct.pack(
        "<12fH", 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 10.0, 0.0, 0.0, 0
    )
    stl_plus_degen = (
        cube_bin_stl[:80] + struct.pack("<I", ntris + 1) + cube_bin_stl[84:] + degen_rec
    )

    ms_stl = show.inspect_mesh("stl", stl_plus_degen)
    mr_stl = show.inspect_mesh("stl", cube_bin_stl)
    assert ms_stl["ok"] is True and mr_stl["ok"] is True
    assert show._meshes_match(ms_stl, mr_stl)[0] is False
    if HAS_TRIMESH:
        assert compare.cmp_mesh(cube_bin_stl, stl_plus_degen, "stl")[0] is False

    # OFF clean cube vs cube + degenerate facet
    cube_off = (
        b"OFF\n8 12 0\n"
        b"0 0 0\n10 0 0\n10 10 0\n0 10 0\n0 0 10\n10 0 10\n10 10 10\n0 10 10\n"
        b"3 0 2 1\n3 0 3 2\n3 4 5 6\n3 4 6 7\n"
        b"3 0 1 5\n3 0 5 4\n3 2 3 7\n3 2 7 6\n"
        b"3 0 4 7\n3 0 7 3\n3 1 2 6\n3 1 6 5\n"
    )
    off_plus_degen = cube_off.replace(b"8 12 0", b"8 13 0") + b"3 0 0 1\n"
    assert (
        show._meshes_match(
            show.inspect_mesh("off", off_plus_degen), show.inspect_mesh("off", cube_off)
        )[0]
        is False
    )
    if HAS_TRIMESH:
        assert compare.cmp_mesh(cube_off, off_plus_degen, "off")[0] is False

    # OBJ clean cube vs cube + degenerate facet
    cube_obj = (
        b"v 0 0 0\nv 10 0 0\nv 10 10 0\nv 0 10 0\n"
        b"v 0 0 10\nv 10 0 10\nv 10 10 10\nv 0 10 10\n"
        b"f 1 3 2\nf 1 4 3\nf 5 6 7\nf 5 7 8\n"
        b"f 1 2 6\nf 1 6 5\nf 3 4 8\nf 3 8 7\n"
        b"f 1 5 8\nf 1 8 4\nf 2 3 7\nf 2 7 6\n"
    )
    obj_plus_degen = cube_obj + b"f 1 1 2\n"
    assert (
        show._meshes_match(
            show.inspect_mesh("obj", obj_plus_degen), show.inspect_mesh("obj", cube_obj)
        )[0]
        is False
    )
    if HAS_TRIMESH:
        assert compare.cmp_mesh(cube_obj, obj_plus_degen, "obj")[0] is False

    # 3MF clean cube vs cube + degenerate triangle
    xml_3mf = _make_3mf_xml("millimeter", "2026-01-01", scale=10.0)
    xml_3mf_degen = xml_3mf.replace(
        "</triangles>", '<triangle v1="0" v2="0" v3="1"/></triangles>'
    )
    assert (
        show._meshes_match(
            show.inspect_3mf_model(xml_3mf_degen), show.inspect_3mf_model(xml_3mf)
        )[0]
        is False
    )
    if HAS_TRIMESH:
        p_g, p_c = tmp_path / "g.3mf", tmp_path / "c.3mf"
        _write_3mf_opc(p_g, xml_3mf)
        _write_3mf_opc(p_c, xml_3mf_degen)
        assert compare.cmp_mesh(p_g.read_bytes(), p_c.read_bytes(), "3mf")[0] is False

    # 3. Legitimate tiny cube (scale=0.01) still passes both validators cleanly
    tiny_stl = _make_cube_stl(0.01)
    assert show.inspect_mesh("stl", tiny_stl)["ok"] is True
    if HAS_TRIMESH:
        assert compare.cmp_mesh(tiny_stl, tiny_stl, "stl")[0] is True

    # 4. Large clean mesh (>1000 faces) with <=0.5% floating-point sliver faces (e.g. CGAL/Manifold
    # minkowski-rounded) must pass both compare.py and show.py, while >0.5% degenerate faces still fail.
    if HAS_TRIMESH:
        import trimesh as _tm

        sphere = _tm.creation.icosphere(subdivisions=4, radius=10.0)  # 5120 faces
        g_stl = sphere.export(file_type="stl")
        n_orig = struct.unpack("<I", g_stl[80:84])[0]
        assert n_orig >= 1000
        sliver = struct.pack(
            "<3f3f3f3fH",
            0.0, 0.0, 1.0,
            0.0, 0.0, 10.0,
            0.0, 0.0, 10.0,
            1e-6, 0.0, 10.0,
            0,
        )
        c_sliver_ok = g_stl[:80] + struct.pack("<I", n_orig + 2) + g_stl[84:] + sliver * 2
        assert compare.cmp_mesh(g_stl, c_sliver_ok, "stl")[0] is True
        assert show._meshes_match(show.inspect_mesh("stl", c_sliver_ok), show.inspect_mesh("stl", g_stl))[0] is True
        n_bad = int(n_orig * 0.01) + 5  # >1% degenerate faces must fail
        c_sliver_bad = g_stl[:80] + struct.pack("<I", n_orig + n_bad) + g_stl[84:] + sliver * n_bad
        assert compare.cmp_mesh(g_stl, c_sliver_bad, "stl")[0] is False
        assert show._meshes_match(show.inspect_mesh("stl", c_sliver_bad), show.inspect_mesh("stl", g_stl))[0] is False


def test_v4_aud16_cov_aud15_png_unknown_critical_and_scanline_length() -> None:
    """[AUD-16 & coverage/AUD-15] PNG validators reject unknown critical chunks and wrong decompressed scanline lengths."""
    import zlib as _zlib

    from PIL import Image

    def _chunk(ctype: bytes, payload: bytes) -> bytes:
        crc = _zlib.crc32(ctype + payload) & 0xFFFFFFFF
        return (
            struct.pack(">I", len(payload)) + ctype + payload + struct.pack(">I", crc)
        )

    valid_png = _make_png(size=(8, 8), fg_box=(1, 1, 6, 6))
    # Parse chunks of valid_png
    pos = 8
    chunks: list[tuple[bytes, bytes]] = []
    while pos < len(valid_png):
        ln = struct.unpack(">I", valid_png[pos : pos + 4])[0]
        ct = valid_png[pos + 4 : pos + 8]
        pl = valid_png[pos + 8 : pos + 8 + ln]
        chunks.append((ct, pl))
        pos += 12 + ln

    # 1. Insert CRC-correct unknown critical chunk ABCD after IHDR -> MUST FAIL both validators
    bad_crit = b"\x89PNG\r\n\x1a\n" + _chunk(*chunks[0]) + _chunk(b"ABCD", b"xyz")
    for ct, pl in chunks[1:]:
        bad_crit += _chunk(ct, pl)
    assert compare._validate_png_chunks(bad_crit) is not None
    assert show._validate_png_chunks(bad_crit) is not None

    # 2. Valid ancillary chunk (tEXt) after IHDR -> MUST PASS both validators
    good_anc = (
        b"\x89PNG\r\n\x1a\n" + _chunk(*chunks[0]) + _chunk(b"tEXt", b"Key\x00Val")
    )
    for ct, pl in chunks[1:]:
        good_anc += _chunk(ct, pl)
    assert compare._validate_png_chunks(good_anc) is None
    assert show._validate_png_chunks(good_anc) is None

    # 3. Excess decompressed scanline bytes (+1 byte and doubled stream) -> MUST FAIL both validators
    raw_idat = _zlib.decompress(b"".join(pl for ct, pl in chunks if ct == b"IDAT"))
    for mutated_raw in (raw_idat + b"\x00", raw_idat + raw_idat):
        bad_len = (
            b"\x89PNG\r\n\x1a\n"
            + _chunk(*chunks[0])
            + _chunk(b"IDAT", _zlib.compress(mutated_raw))
            + _chunk(b"IEND", b"")
        )
        assert compare._validate_png_chunks(bad_len) is not None
        assert show._validate_png_chunks(bad_len) is not None

    # 4. Valid Adam7 interlaced PNG (both odd 7x5 and 8x8) -> MUST PASS both validators
    for sz in ((7, 5), (8, 8)):
        buf = io.BytesIO()
        Image.new("RGBA", sz, (10, 20, 30, 255)).save(buf, format="PNG", interlace=True)
        adam7_png = buf.getvalue()
        assert compare._validate_png_chunks(adam7_png) is None
        assert show._validate_png_chunks(adam7_png) is None


def test_v4_cua_sessions_widescreen_and_live_clipboard_registry() -> None:
    """Verify all v4 CUA session fixes, 1280x800 wide-screen shell session, and live e-clipboard-live registration."""
    import gui_driver
    import gui_grade
    import gui_sessions
    import tomllib

    # 1. No nonexistent 'Window > Hide Editor' anywhere in tests/cua/
    for p in [CUA_DIR / "context.md", *sorted((CUA_DIR / "sessions").glob("*.toml"))]:
        txt = p.read_text(encoding="utf-8")
        assert "Window > Hide Editor" not in txt, p.name

    # 2. Session-specific v4 audit fixes
    s01 = (
        CUA_DIR / "sessions" / "01-main-window-preview-render-view-controls.toml"
    ).read_text(encoding="utf-8")
    assert "Copy Viewport Distance" in s01 and "separately" in s01
    s05 = (CUA_DIR / "sessions" / "05-customizer-two-d-animate.toml").read_text(
        encoding="utf-8"
    )
    assert "New set 1" in s05 and "Animate` tab" in s05
    s08 = (CUA_DIR / "sessions" / "08-files-tabs.toml").read_text(encoding="utf-8")
    assert "clip-raw 75" in s08
    s09 = (
        CUA_DIR / "sessions" / "09-design-windows-measurement-heavy-render.toml"
    ).read_text(encoding="utf-8")
    assert "completed measurement popup" in s09
    s10 = (
        CUA_DIR / "sessions" / "10-picking-completion-dependency-reload.toml"
    ).read_text(encoding="utf-8")
    assert "s/^count = 2;/count = 5;/" in s10
    s11 = (
        CUA_DIR / "sessions" / "11-export-guards-window-reset-data-open.toml"
    ).read_text(encoding="utf-8")
    assert "temporarily show the Editor dock" in s11

    # 3. Wide-screen 1280x800 CUA session + cua_stage.sh launchers
    s12_path = CUA_DIR / "sessions" / "12-widescreen-shell.toml"
    assert s12_path.is_file()
    s12_data = tomllib.loads(s12_path.read_text(encoding="utf-8"))
    ids = [c["id"] for c in s12_data["criterion"]]
    assert ids == ["widescreen.1", "widescreen.2", "widescreen.3"]
    cua_sh = (CUA_DIR / "cua_stage.sh").read_text(encoding="utf-8")
    assert (
        "run-submission-wide" in cua_sh
        and "run-reference-wide" in cua_sh
        and "raise-wide" in cua_sh
    )

    # 4. Live-gold clipboard session registered without altering pinned SESSIONS manifest
    assert "e-clipboard" in gui_sessions.SESSIONS
    assert "e-clipboard-live" in gui_sessions.LIVE_SESSIONS
    live_ops = gui_sessions.LIVE_SESSIONS["e-clipboard-live"]["ops"]
    assert ("clip", "cut-clip", "txt", False) in live_ops
    assert ("clip", "copy-clip", "txt", False) in live_ops
    assert hasattr(gui_grade, "run_live_gui_sessions")
    import inspect

    assert "clear" in inspect.signature(gui_driver.Driver.clip).parameters
    verify_py = (TASK_ROOT / "tests" / "verify.py").read_text(encoding="utf-8")
    assert '"--gold-bin"' in verify_py


def test_v5_cov_aud01_live_gui_gold_uid_and_session_alignment(
    tmp_path: Path, monkeypatch
) -> None:
    """[v5 coverage/AUD-01, AUD-02, AUD-06, json-tab-reuse] Live gold GUI subprocess MUST NOT inherit
    OPENSCAD_RUN_AS=10001; candidate still runs as 10001; sessions 10/11/12 match real RC1."""
    gold_bin = tmp_path / "gold_openscad"
    cand_bin = tmp_path / "cand_openscad"
    gold_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    cand_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    gold_bin.chmod(0o700)
    cand_bin.chmod(0o755)
    out_dir = tmp_path / "out"
    out_dir.mkdir()

    # Simulate production verify.py exporting OPENSCAD_RUN_AS=10001 into gui_grade.py
    monkeypatch.setenv("OPENSCAD_RUN_AS", "10001")
    recorded: list[tuple[list[str], dict[str, str]]] = []

    class _FakeProc:
        def __init__(self, cmd, env=None, **_kw):
            recorded.append((list(cmd), dict(env or {})))
            self.pid = 99999
            run_out = Path(cmd[3])
            (run_out / "state").mkdir(parents=True, exist_ok=True)
            (run_out / "status").write_text("ok rc=0\n", encoding="utf-8")
            (run_out / "state" / "cut-clip.txt").write_text(
                "cube(10);\n", encoding="utf-8"
            )
            (run_out / "state" / "after-cut-paste.txt").write_text(
                "// hdr\ncube(10);\n", encoding="utf-8"
            )
            (run_out / "state" / "copy-clip.txt").write_text(
                "// hdr\n", encoding="utf-8"
            )
            (run_out / "state" / "after-copy-paste.txt").write_text(
                "// hdr\ncube(10);\n// hdr\n// hdr\n", encoding="utf-8"
            )

        def wait(self, timeout=None):
            return 0

    monkeypatch.setattr(gui_grade.subprocess, "Popen", _FakeProc)
    res = gui_grade.run_live_gui_sessions(
        str(gold_bin),
        str(cand_bin),
        str(tmp_path),
        str(out_dir),
        deadline=1e18,
        uid=10001,
    )
    assert len(res) == 1 and res[0]["passed"] == res[0]["total"] == 4
    assert len(recorded) == 2
    gold_cmd, gold_env = recorded[0]
    cand_cmd, cand_env = recorded[1]
    # Gold subprocess MUST explicitly override UID to 0 in both argv and env
    g_uid_idx = gold_cmd.index("--uid")
    assert gold_cmd[g_uid_idx + 1] == "0", gold_cmd
    assert gold_env.get("OPENSCAD_RUN_AS") == "0", gold_env
    # Candidate subprocess MUST keep isolated UID 10001 in both argv and env
    c_uid_idx = cand_cmd.index("--uid")
    assert cand_cmd[c_uid_idx + 1] == "10001", cand_cmd
    assert cand_env.get("OPENSCAD_RUN_AS") == "10001", cand_env

    # Verify gui_driver.py parses --uid 0 as explicit 0 (NOT falling back to OPENSCAD_RUN_AS=10001)
    driver_src = (VERIFIER_DIR / "gui_driver.py").read_text(encoding="utf-8")
    assert 'ap.add_argument("--uid", type=int, default=None)' in driver_src
    assert re.search(r"args\.uid\s+if\s+args\.uid\s+is\s+not\s+None", driver_src)

    # Verify session 10, 11, 12 RC1 alignment fixes
    s10 = (
        CUA_DIR / "sessions" / "10-picking-completion-dependency-reload.toml"
    ).read_text(encoding="utf-8")
    assert "Ctrl+End" in s10 and "collapse the selection" in s10

    s11 = (
        CUA_DIR / "sessions" / "11-export-guards-window-reset-data-open.toml"
    ).read_text(encoding="utf-8")
    assert "tab reuse or creation" in s11

    s12 = (CUA_DIR / "sessions" / "12-widescreen-shell.toml").read_text(
        encoding="utf-8"
    )
    assert "full unclipped 3D view toolbar" not in s12
    assert "category sidebar" not in s12
    assert "overflow behavior" in s12 and "horizontal category strip" in s12


def test_v7_aud01_3mf_core_namespace_validation(tmp_path: Path) -> None:
    """[v7 AUD-01] Both show.py and compare.py require the 3MF core namespace on root and external parts."""
    core_ns = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
    prod_ns = "http://schemas.microsoft.com/3dmanufacturing/production/2015/06"
    rels_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Target="/3D/3dmodel.model" Id="rel0" '
        'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>'
        "</Relationships>"
    )

    ct_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
        "</Types>"
    )

    def _pack_3mf(parts: dict[str, str]) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("[Content_Types].xml", ct_xml)
            zf.writestr("_rels/.rels", rels_xml)
            for k, v in parts.items():
                zf.writestr(k, v)
        return buf.getvalue()

    def _cube_body(pfx: str = "") -> str:
        t = (lambda name: f"{pfx}:{name}") if pfx else (lambda name: name)
        verts = [
            (0, 0, 0),
            (10, 0, 0),
            (10, 10, 0),
            (0, 10, 0),
            (0, 0, 10),
            (10, 0, 10),
            (10, 10, 10),
            (0, 10, 10),
        ]
        tris = [
            (0, 2, 1),
            (0, 3, 2),
            (4, 5, 6),
            (4, 6, 7),
            (0, 1, 5),
            (0, 5, 4),
            (2, 3, 7),
            (2, 7, 6),
            (0, 4, 7),
            (0, 7, 3),
            (1, 2, 6),
            (1, 6, 5),
        ]
        v_xml = "".join(
            f'<{t("vertex")} x="{x}" y="{y}" z="{z}"/>' for x, y, z in verts
        )
        t_xml = "".join(
            f'<{t("triangle")} v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in tris
        )
        return (
            f'<{t("resources")}><{t("object")} id="1" type="model">'
            f"<{t('mesh')}><{t('vertices')}>{v_xml}</{t('vertices')}>"
            f"<{t('triangles')}>{t_xml}</{t('triangles')}></{t('mesh')}>"
            f"</{t('object')}></{t('resources')}>"
            f'<{t("build")}><{t("item")} objectid="1"/></{t("build")}>'
        )

    valid_default = _pack_3mf(
        {
            "3D/3dmodel.model": (
                f'<?xml version="1.0" encoding="UTF-8"?>'
                f'<model unit="millimeter" xmlns="{core_ns}">{_cube_body()}</model>'
            )
        }
    )
    valid_prefixed = _pack_3mf(
        {
            "3D/3dmodel.model": (
                f'<?xml version="1.0" encoding="UTF-8"?>'
                f'<c:model unit="millimeter" xmlns:c="{core_ns}">{_cube_body("c")}</c:model>'
            )
        }
    )
    foreign_ns = _pack_3mf(
        {
            "3D/3dmodel.model": (
                '<?xml version="1.0" encoding="UTF-8"?>'
                f'<model unit="millimeter" xmlns="http://www.w3.org/2000/svg">{_cube_body()}</model>'
            )
        }
    )
    missing_ns = _pack_3mf(
        {
            "3D/3dmodel.model": (
                '<?xml version="1.0" encoding="UTF-8"?>'
                f'<model unit="millimeter">{_cube_body()}</model>'
            )
        }
    )
    bad_ext_part = _pack_3mf(
        {
            "3D/3dmodel.model": (
                '<?xml version="1.0" encoding="UTF-8"?>'
                f'<model unit="millimeter" xmlns="{core_ns}" xmlns:p="{prod_ns}">'
                '<resources><object id="2" type="model"><components>'
                '<component objectid="1" p:path="/3D/Objects/ext.model"/>'
                "</components></object></resources>"
                '<build><item objectid="2"/></build></model>'
            ),
            "3D/Objects/ext.model": (
                '<?xml version="1.0" encoding="UTF-8"?>'
                f'<model unit="millimeter" xmlns="http://www.w3.org/2000/svg">{_cube_body()}</model>'
            ),
        }
    )

    # show.py: valid default & prefixed accepted; foreign, missing, and bad external part rejected
    def _inspect_show(pkg_bytes: bytes) -> dict:
        with zipfile.ZipFile(io.BytesIO(pkg_bytes)) as zf:
            xml_txt = zf.read("3D/3dmodel.model").decode("utf-8")
            return show.inspect_3mf_model(xml_txt, zf=zf, model_path="3D/3dmodel.model")

    info_def = _inspect_show(valid_default)
    info_pfx = _inspect_show(valid_prefixed)
    assert info_def["ok"] is True and info_def["faces"] == 12
    assert info_pfx["ok"] is True and info_pfx["faces"] == 12
    assert _inspect_show(foreign_ns)["ok"] is False
    assert _inspect_show(missing_ns)["ok"] is False
    assert _inspect_show(bad_ext_part)["ok"] is False

    # compare.py namespace validator runs even without trimesh; full package parser & cmp_mesh run when trimesh is present
    import xml.etree.ElementTree as ET

    with zipfile.ZipFile(io.BytesIO(valid_default)) as zf:
        compare._validate_3mf_part_ns(
            ET.fromstring(zf.read("3D/3dmodel.model")), "3D/3dmodel.model"
        )
    with zipfile.ZipFile(io.BytesIO(valid_prefixed)) as zf:
        compare._validate_3mf_part_ns(
            ET.fromstring(zf.read("3D/3dmodel.model")), "3D/3dmodel.model"
        )
    for bad_pkg in (foreign_ns, missing_ns):
        with zipfile.ZipFile(io.BytesIO(bad_pkg)) as zf:
            with pytest.raises(ValueError, match="namespace"):
                compare._validate_3mf_part_ns(
                    ET.fromstring(zf.read("3D/3dmodel.model")), "3D/3dmodel.model"
                )

    if HAS_TRIMESH:
        assert compare._parse_3mf_package(valid_default)["unit"] == "millimeter"
        assert compare._parse_3mf_package(valid_prefixed)["unit"] == "millimeter"
        for bad_pkg in (foreign_ns, missing_ns, bad_ext_part):
            with pytest.raises(ValueError, match="namespace"):
                compare._parse_3mf_package(bad_pkg)
        assert compare.cmp_mesh(valid_default, valid_prefixed, "3mf")[0] is True
        assert compare.cmp_mesh(valid_default, foreign_ns, "3mf")[0] is False
        assert compare.cmp_mesh(valid_default, missing_ns, "3mf")[0] is False
        assert compare.cmp_mesh(valid_default, bad_ext_part, "3mf")[0] is False


def test_v7_aud02_zeroed_geometry_statistics_rejected() -> None:
    """[v7 AUD-02] Zeroed geometry counts fail on nonempty models; nonzero alternate counts and 0==0 empty models pass."""
    ref_summary = {
        "geometry": {
            "dimensions": 3,
            "convex": True,
            "triangles": 12,
            "facets": 12,
            "vertices": 8,
            "edges": 18,
            "halfedges": 36,
            "halffacets": 24,
            "simple": True,
        },
        "bounding_box": {"min": [0, 0, 0], "max": [10, 10, 10], "size": [10, 10, 10]},
    }
    cand_alt_tri = {
        "geometry": {
            "dimensions": 3,
            "convex": True,
            "triangles": 24,
            "facets": 24,
            "vertices": 14,
            "edges": 36,
            "halfedges": 72,
            "halffacets": 48,
            "simple": True,
        },
        "bounding_box": {"min": [0, 0, 0], "max": [10, 10, 10], "size": [10, 10, 10]},
    }
    cand_zero_facets = json.loads(json.dumps(ref_summary))
    cand_zero_facets["geometry"]["facets"] = 0
    cand_zero_verts = json.loads(json.dumps(ref_summary))
    cand_zero_verts["geometry"]["vertices"] = 0

    assert (
        compare.compare(
            "summary.json",
            json.dumps(ref_summary).encode(),
            json.dumps(cand_alt_tri).encode(),
        )[0]
        is True
    )
    assert (
        compare.compare(
            "summary.json",
            json.dumps(ref_summary).encode(),
            json.dumps(cand_zero_facets).encode(),
        )[0]
        is False
    )
    assert (
        compare.compare(
            "summary.json",
            json.dumps(ref_summary).encode(),
            json.dumps(cand_zero_verts).encode(),
        )[0]
        is False
    )

    # Empty-model control: 0 == 0 passes; nonempty vs 0 fails
    ref_empty = {
        "geometry": {"dimensions": 3, "facets": 0, "vertices": 0},
        "bounding_box": {"min": [0, 0, 0], "max": [0, 0, 0], "size": [0, 0, 0]},
    }
    cand_empty = json.loads(json.dumps(ref_empty))
    cand_nonempty = json.loads(json.dumps(ref_empty))
    cand_nonempty["geometry"]["facets"] = 12
    assert (
        compare.compare(
            "summary.json",
            json.dumps(ref_empty).encode(),
            json.dumps(cand_empty).encode(),
        )[0]
        is True
    )
    assert (
        compare.compare(
            "summary.json",
            json.dumps(ref_empty).encode(),
            json.dumps(cand_nonempty).encode(),
        )[0]
        is False
    )

    # Human-readable summary/console masking preserves 0 vs positive counts across all 3 normalizers
    txt_pos1 = "Top level object is a 3D object:\n   Vertices:          8\n   Facets:           12\n"
    txt_pos2 = "Top level object is a 3D object:\n   Vertices:         16\n   Facets:           24\n"
    txt_zero = "Top level object is a 3D object:\n   Vertices:          0\n   Facets:            0\n"
    assert replay.normalise_summary_stderr(txt_pos1) == replay.normalise_summary_stderr(
        txt_pos2
    )
    assert replay.normalise_summary_stderr(txt_pos1) != replay.normalise_summary_stderr(
        txt_zero
    )
    assert replay.normalise_render_stderr(txt_pos1) == replay.normalise_render_stderr(
        txt_pos2
    )
    assert replay.normalise_render_stderr(txt_pos1) != replay.normalise_render_stderr(
        txt_zero
    )
    assert show.as_compared(txt_pos1) == show.as_compared(txt_pos2)
    assert show.as_compared(txt_pos1) != show.as_compared(txt_zero)
    assert gui_grade.normalise_state(
        "s", "console.txt", txt_pos1.encode()
    ) == gui_grade.normalise_state("s", "console.txt", txt_pos2.encode())
    assert gui_grade.normalise_state(
        "s", "console.txt", txt_pos1.encode()
    ) != gui_grade.normalise_state("s", "console.txt", txt_zero.encode())


def test_v7_cov_aud01_summary_stderr_non_render_diagnostics(tmp_path: Path) -> None:
    """[v7 coverage/AUD-01] --summary stderr does not falsely demand cache/time on non-render ECHO/parser-error steps."""
    import hashlib

    master = tmp_path / "master"
    for d in ("data", "examples", "libraries", "gen"):
        (master / d).mkdir(parents=True)
    (master / "gen" / "ok.scad").write_text('echo("hi"); cube(3);\n', encoding="utf-8")
    (master / "gen" / "bad.scad").write_text("cube(;\n", encoding="utf-8")
    rec = tmp_path / "rec"

    def _run_case(
        group: str,
        argv: list[str],
        gold_rc: int,
        gold_err: str,
        gold_files: dict[str, bytes],
        fake_script: str,
        *,
        stderr_has_time: bool | None = None,
        stderr_has_cache: bool | None = None,
    ) -> dict:
        g_dir = rec / "files" / group / "1" / "0"
        g_dir.mkdir(parents=True, exist_ok=True)
        (g_dir / "stderr").write_text(gold_err, encoding="utf-8")
        (g_dir / "stdout").write_bytes(b"")
        rec_files = {}
        stab_files = {}
        for rel, body in gold_files.items():
            dst = g_dir / "outputs" / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(body)
            rec_files[rel] = {
                "sha": hashlib.sha256(body).hexdigest()[:16],
                "size": len(body),
            }
            stab_files[rel] = True
        msg_lines = "\n".join(
            l for l in gold_err.splitlines() if replay.MESSAGE.match(l)
        ).encode()
        step_rec: dict = {
            "rc": gold_rc,
            "time": 0.01,
            "stdout": hashlib.sha256(b"").hexdigest()[:16],
            "stdout_size": 0,
            "stderr": hashlib.sha256(gold_err.encode()).hexdigest()[:16],
            "messages": hashlib.sha256(msg_lines).hexdigest()[:16],
            "files": rec_files,
            "fixtures": [],
            "stable": {
                "rc": True,
                "stdout": True,
                "stderr": True,
                "messages": True,
                "same_file_set": True,
                "files": stab_files,
            },
        }
        if stderr_has_time is not None:
            step_rec["stderr_has_time"] = stderr_has_time
        if stderr_has_cache is not None:
            step_rec["stderr_has_cache"] = stderr_has_cache
        case = {
            "group": group,
            "source": "gen",
            "suite": "cli-summary",
            "steps": [{"argv": argv}],
            "record": [step_rec],
        }
        fake = tmp_path / f"fake_{group}.py"
        fake.write_text("#!/usr/bin/env python3\n" + fake_script, encoding="utf-8")
        fake.chmod(0o755)
        args_ns = types.SimpleNamespace(candidate=str(fake), deadline=float("inf"))
        steps_res = replay.run_case(case, str(rec), args_ns, str(master))
        return {
            "pass": all(s["ok"] for s in steps_res),
            "steps": steps_res,
        }

    # 1. Non-render CSG export with --summary all and ECHO: "hi" (legacy record without flags) -> PASS
    csg_body = b"cube(size = [3, 3, 3], center = false);\n"
    res_csg = _run_case(
        "csg_echo",
        ["-o", "{OUT}/a.csg", "--summary", "all", "{GEN}/ok.scad"],
        0,
        'ECHO: "hi"\n',
        {"{OUT}/a.csg": csg_body},
        (
            "import sys\n"
            "out = sys.argv[sys.argv.index('-o') + 1]\n"
            f"open(out, 'wb').write({csg_body!r})\n"
            "sys.stderr.write('ECHO: \"hi\"\\n')\n"
        ),
    )
    assert res_csg["pass"] is True, res_csg
    assert "summary-stderr" not in res_csg["steps"][0]["checks"]

    # 2. Failed parser error with --summary all (rc=1, no cache/time lines) -> PASS
    err_parse = "ERROR: Parser error: syntax error in file {GEN}/bad.scad, line 1\n"
    res_bad = _run_case(
        "bad_parse",
        ["-o", "{OUT}/bad.stl", "--summary", "all", "{GEN}/bad.scad"],
        1,
        err_parse,
        {},
        (
            "import sys\n"
            "scad = sys.argv[-1]\n"
            'sys.stderr.write(f"ERROR: Parser error: syntax error in file {scad}, line 1\\n")\n'
            "sys.exit(1)\n"
        ),
    )
    assert res_bad["pass"] is True, res_bad
    assert "summary-stderr" not in res_bad["steps"][0]["checks"]

    # 3. Real render summary omitting time/cache MUST still FAIL
    gold_render_err = (
        "Geometries in cache: 1\n"
        "Geometry cache size in bytes: 856\n"
        "Top level object is a 3D object (PolySet):\n"
        "   Convex:       yes\n"
        "   Facets:         6\n"
    )
    cube_stl = _make_cube_stl(3.0)
    res_missing_time = _run_case(
        "render_no_time",
        ["-o", "{OUT}/a.stl", "--summary", "all", "{GEN}/ok.scad"],
        0,
        gold_render_err,
        {"{OUT}/a.stl": cube_stl},
        (
            "import sys\n"
            "out = sys.argv[sys.argv.index('-o') + 1]\n"
            f"open(out, 'wb').write({cube_stl!r})\n"
            f"sys.stderr.write({gold_render_err!r})\n"
        ),
        stderr_has_time=True,
        stderr_has_cache=True,
    )
    assert res_missing_time["pass"] is False
    assert (
        "missing 'Total rendering time'"
        in res_missing_time["steps"][0]["checks"]["summary-stderr"][1]
    )


def test_v7_export_pdf_1px_shift_and_page_size_verdict(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    """[v7 06-export/export-pdf-raster-overgrade] 1-2px PDF registration shift passes with PAGE SIZE: SAME; blank/wrong artwork/wrong size fail."""
    from PIL import Image, ImageChops, ImageDraw

    def _make_thin_artwork() -> Image.Image:
        img = Image.new("RGB", (300, 200), (255, 255, 255))
        draw = ImageDraw.Draw(img)
        draw.rectangle([40, 40, 250, 150], outline=(40, 40, 40), width=1)
        draw.ellipse([70, 70, 120, 120], outline=(40, 40, 40), width=1)
        draw.line([140, 70, 220, 120], fill=(40, 40, 40), width=1)
        return img

    ref_img = _make_thin_artwork()
    shift1_img = ImageChops.offset(ref_img, 1, 1)
    shift2_img = ImageChops.offset(ref_img, -2, 1)
    blank_img = Image.new("RGB", (300, 200), (255, 255, 255))
    wrong_img = ImageChops.offset(ref_img, 40, 0)

    def _to_png_bytes(im: Image.Image) -> bytes:
        b = io.BytesIO()
        im.save(b, format="PNG")
        return b.getvalue()

    assert (
        show._compare_pdf_rasters(_to_png_bytes(shift1_img), _to_png_bytes(ref_img))[0]
        is True
    )
    assert (
        show._compare_pdf_rasters(_to_png_bytes(shift2_img), _to_png_bytes(ref_img))[0]
        is True
    )
    assert (
        show._compare_pdf_rasters(_to_png_bytes(blank_img), _to_png_bytes(ref_img))[0]
        is False
    )
    assert (
        show._compare_pdf_rasters(_to_png_bytes(wrong_img), _to_png_bytes(ref_img))[0]
        is False
    )

    # End-to-end cmd_pdf output check (PAGE SIZE: SAME + RESULT: SAME for 1px shift; DIFFERENT for wrong page size)
    sub, ref = tmp_path / "sub", tmp_path / "ref"
    sub.mkdir()
    ref.mkdir()
    (sub / "out.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")
    (ref / "out.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")
    monkeypatch.setattr(
        show,
        "SIDES",
        (
            ("SUBMISSION", str(sub), str(sub), ":2"),
            ("REFERENCE", str(ref), str(ref), ":3"),
        ),
    )
    a4_raw = b"Pages:          1\nPage size:      841.89 x 595.28 pts (A4)\n"
    letter_raw = b"Pages:          1\nPage size:      612 x 792 pts (letter)\n"

    def _fake_pdfinfo(cmd, input=None, **_kw):
        assert cmd[:1] == ["pdfinfo"]
        out = letter_raw if input == b"%PDF-1.4\nLETTER\n%%EOF\n" else a4_raw
        return types.SimpleNamespace(returncode=0, stdout=out, stderr=b"")

    monkeypatch.setattr(show.subprocess, "run", _fake_pdfinfo)
    monkeypatch.setattr(
        show,
        "_raster_pdf_first_page",
        lambda b: (
            _to_png_bytes(shift1_img)
            if b == b"%PDF-1.4\nSUB\n%%EOF\n"
            else _to_png_bytes(ref_img),
            "",
        ),
    )
    (sub / "out.pdf").write_bytes(b"%PDF-1.4\nSUB\n%%EOF\n")
    (ref / "out.pdf").write_bytes(b"%PDF-1.4\nREF\n%%EOF\n")
    show.cmd_pdf(["out.pdf"])
    out_ok = capsys.readouterr().out
    assert "PAGE SIZE: SAME" in out_ok and "RESULT: SAME" in out_ok

    (sub / "out.pdf").write_bytes(b"%PDF-1.4\nLETTER\n%%EOF\n")
    show.cmd_pdf(["out.pdf"])
    out_sz = capsys.readouterr().out
    assert "PAGE SIZE: DIFFERENT" in out_sz and "RESULT: DIFFERENT" in out_sz


def test_v7_cov_aud02_aud03_docks_focus_customizer_backups_and_fixtures(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    """[v7 coverage/AUD-02, AUD-03, 05-anim-fixture] Companion backup ID parity, focus nav & backup criteria, and canonical models."""
    sub_h, ref_h = tmp_path / "hsub", tmp_path / "href"
    sub_b = sub_h / ".local" / "share" / "OpenSCAD" / "backups"
    ref_b = ref_h / ".local" / "share" / "OpenSCAD" / "backups"
    sub_b.mkdir(parents=True)
    ref_b.mkdir(parents=True)
    monkeypatch.setattr(
        show,
        "SIDES",
        (
            ("SUBMISSION", str(tmp_path), str(sub_h), ":2"),
            ("REFERENCE", str(tmp_path), str(ref_h), ":3"),
        ),
    )
    scad_body = "cube(10);\n"
    json_body = (
        '{"fileFormatVersion": "1", "parameterSets": {"New set 1": {"w": "10"}}}\n'
    )
    (ref_b / "enclosure-backup-RefID01.scad").write_text(scad_body, encoding="utf-8")
    (ref_b / "enclosure-backup-RefID01.json").write_text(json_body, encoding="utf-8")
    (sub_b / "enclosure-backup-SubID99.scad").write_text(scad_body, encoding="utf-8")
    (sub_b / "enclosure-backup-SubID99.json").write_text(json_body, encoding="utf-8")

    show.cmd_backups(["40"])
    out_same = capsys.readouterr().out
    assert "RESULT: SAME" in out_same

    # Mismatched companion backup IDs on submission MUST FAIL
    (sub_b / "enclosure-backup-SubID99.json").unlink()
    (sub_b / "enclosure-backup-SubOther.json").write_text(json_body, encoding="utf-8")
    show.cmd_backups(["40"])
    out_mismatch = capsys.readouterr().out
    assert (
        "RESULT: DIFFERENT" in out_mismatch and "companion backup files" in out_mismatch
    )

    # Canonical models & CUA criteria presence
    assert (CUA_DIR / "models" / "anim.scad").is_file()
    assert (CUA_DIR / "models" / "solid.scad").is_file()
    assert "$t" in (CUA_DIR / "models" / "anim.scad").read_text(encoding="utf-8")

    s05 = (CUA_DIR / "sessions" / "05-customizer-two-d-animate.toml").read_text(
        encoding="utf-8"
    )
    assert 'id = "customizer.10"' in s05 and "enclosure-backup-*.json" in s05

    s06 = (CUA_DIR / "sessions" / "06-export.toml").read_text(encoding="utf-8")
    assert "PAGE SIZE: SAME" in s06

    s07 = (CUA_DIR / "sessions" / "07-docks-preferences.toml").read_text(
        encoding="utf-8"
    )
    assert (
        'id = "docks.7"' in s07
        and "Ctrl+J" in s07
        and "Ctrl+K" in s07
        and "Ctrl+H" in s07
    )
