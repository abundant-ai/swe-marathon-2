"""Unit and regression tests for the kicad-rebuild verifier."""

from __future__ import annotations

import bz2
import errno
import gzip
import hashlib
import importlib.util
import io
import json
import lzma
import math
import os
import stat
import struct
import subprocess
import sys
import tarfile
import time
import types
import zipfile
import zlib
from pathlib import Path
from unittest import mock

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))

import verify as V
from verifier import compare as C
from verifier import models as M
from verifier import normalise as N
from verifier import recorded as R
from verifier import render as REN
from verifier import source as S
from verifier.checks import test_build as TB
from verifier.checks import test_recorded_runs as TR
from verifier.contracts import EvaluationError, Test, VerificationContext

TASK_ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = TASK_ROOT / "tests"


# ---------- helpers ----------
def _build_3d_pdf(
    *,
    creation_date: bytes = b"D:20261201120000Z",
    mod_date: bytes = b"D:20261201120000Z",
    title: bytes = b"abc123",
    doc_id: bytes = b"<0123456789abcdef><0123456789abcdef>",
    u3d_payload: bytes = b"U3D\x00\x01\x02\x03\x04mesh-payload",
    media_box: bytes = b"[0 0 612 792]",
    compress: bool = False,
    compress_level: int = 6,
    reorder_objs: bool = False,
    annot_m_date: bytes | None = None,
    include_3d: bool = True,
) -> bytes:
    """Build a valid synthetic 3D PDF with accurate xref offsets."""
    stream_bytes = (
        zlib.compress(u3d_payload, level=compress_level) if compress else u3d_payload
    )
    filt = b"/Filter /FlateDecode " if compress else b""
    content_raw = b"q 1 0 0 1 0 0 cm Q"
    content_bytes = (
        zlib.compress(content_raw, level=compress_level) if compress else content_raw
    )

    if reorder_objs:
        # Different indirect object numbering for the exact same graph
        cat_id, pages_id, page_id, content_id, annot_id, u3d_id, info_id = (
            7,
            6,
            5,
            4,
            3,
            2,
            1,
        )
    else:
        cat_id, pages_id, page_id, content_id, annot_id, u3d_id, info_id = (
            1,
            2,
            3,
            4,
            5,
            6,
            7,
        )

    annot_m = b"" if annot_m_date is None else b" /M (" + annot_m_date + b")"
    annots_entry = f" /Annots [{annot_id} 0 R]".encode() if include_3d else b""

    objs: dict[int, bytes] = {
        cat_id: f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode(),
        pages_id: f"<< /Type /Pages /Kids [{page_id} 0 R] /Count 1 >>".encode(),
        page_id: (
            f"<< /Type /Page /Parent {pages_id} 0 R /MediaBox ".encode()
            + media_box
            + f" /Contents {content_id} 0 R".encode()
            + annots_entry
            + b" >>"
        ),
        content_id: (
            b"<< "
            + filt
            + f"/Length {len(content_bytes)} >>\nstream\n".encode()
            + content_bytes
            + b"\nendstream"
        ),
        info_id: (
            b"<< /Creator (KiCad) /CreationDate ("
            + creation_date
            + b") /ModDate ("
            + mod_date
            + b") /Title ("
            + title
            + b") >>"
        ),
    }
    if include_3d:
        objs[annot_id] = (
            f"<< /Type /Annot /Subtype /3D /Rect [0 0 612 792] /3DD {u3d_id} 0 R".encode()
            + annot_m
            + b" >>"
        )
        objs[u3d_id] = (
            b"<< /Type /3D /Subtype /U3D "
            + filt
            + f"/Length {len(stream_bytes)} >>\nstream\n".encode()
            + stream_bytes
            + b"\nendstream"
        )

    buf = bytearray(b"%PDF-1.6\n%\xe2\xe3\xcf\xd3\n")
    offsets: dict[int, int] = {}
    for oid in sorted(objs):
        offsets[oid] = len(buf)
        buf.extend(f"{oid} 0 obj\n".encode())
        buf.extend(objs[oid])
        buf.extend(b"\nendobj\n")
    xref_pos = len(buf)
    max_id = max(offsets)
    buf.extend(f"xref\n0 {max_id + 1}\n0000000000 65535 f \n".encode())
    for oid in range(1, max_id + 1):
        if oid in offsets:
            buf.extend(f"{offsets[oid]:010d} 00000 n \n".encode())
        else:
            buf.extend(b"0000000000 65535 f \n")
    buf.extend(
        f"trailer\n<< /Size {max_id + 1} /Root {cat_id} 0 R /Info {info_id} 0 R /ID [".encode()
        + doc_id
        + b"] >>\nstartxref\n"
        + f"{xref_pos}\n%%EOF\n".encode()
    )
    return bytes(buf)


def _finalize_classic_pdf(
    objs: list[tuple[int, bytes]],
    *,
    root: int = 1,
    info: int | None = None,
    version: bytes = b"1.6",
) -> bytes:
    """Assemble a structurally valid classic-xref PDF with exact byte offsets, startxref, and %%EOF."""
    buf = bytearray(b"%PDF-" + version + b"\n")
    offs: dict[int, int] = {}
    for oid, body in objs:
        offs[oid] = len(buf)
        buf.extend(f"{oid} 0 obj\n".encode() + body + b"\nendobj\n")
    xref_off = len(buf)
    max_id = max(offs) if offs else 0
    buf.extend(f"xref\n0 {max_id + 1}\n0000000000 65535 f \n".encode())
    for oid in range(1, max_id + 1):
        if oid in offs:
            buf.extend(f"{offs[oid]:010d} 00000 n \n".encode())
        else:
            buf.extend(b"0000000000 65535 f \n")
    info_s = f" /Info {info} 0 R" if info is not None else ""
    buf.extend(
        f"trailer\n<< /Size {max_id + 1} /Root {root} 0 R{info_s} >>\n"
        f"startxref\n{xref_off}\n%%EOF\n".encode()
    )
    return bytes(buf)


def _build_pdf_with_objstm(
    u3d_payload: bytes = b"U3D\x00\x01\x02\x03\x04mesh-payload",
) -> bytes:
    """Build a valid PDF 1.5+ 3D PDF using /ObjStm and a populated /XRef stream."""
    # Objects 1 (Catalog), 2 (Pages), 3 (Page), 5 (3D Annot), 7 (Info) inside ObjStm 10
    embedded = [
        (1, b"<< /Type /Catalog /Pages 2 0 R >>"),
        (2, b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>"),
        (
            3,
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Annots [5 0 R] >>",
        ),
        (5, b"<< /Type /Annot /Subtype /3D /Rect [0 0 612 792] /3DD 6 0 R >>"),
        (
            7,
            b"<< /Creator (KiCad) /CreationDate (D:20261201120000+00'00') /Title (longer-random-title) >>",
        ),
    ]
    hdr_parts = []
    body_parts = []
    off = 0
    for oid, body in embedded:
        hdr_parts.append(f"{oid} {off}".encode())
        body_parts.append(body)
        off += len(body) + 1
    hdr = b" ".join(hdr_parts) + b"\n"
    stm_plain = hdr + b"\n".join(body_parts)
    stm_comp = zlib.compress(stm_plain)

    content_raw = b"q 1 0 0 1 0 0 cm Q"
    buf = bytearray(b"%PDF-1.6\n")
    off_4 = len(buf)
    buf.extend(
        f"4 0 obj\n<< /Length {len(content_raw)} >>\nstream\n".encode()
        + content_raw
        + b"\nendstream\nendobj\n"
    )
    off_6 = len(buf)
    buf.extend(
        f"6 0 obj\n<< /Type /3D /Subtype /U3D /Length {len(u3d_payload)} >>\nstream\n".encode()
        + u3d_payload
        + b"\nendstream\nendobj\n"
    )
    off_10 = len(buf)
    buf.extend(
        f"10 0 obj\n<< /Type /ObjStm /N {len(embedded)} /First {len(hdr)} /Filter /FlateDecode /Length {len(stm_comp)} >>\nstream\n".encode()
        + stm_comp
        + b"\nendstream\nendobj\n"
    )
    off_11 = len(buf)
    # Build /XRef entries for objects 0..11 (W = [1, 4, 2])
    xref_rows: dict[int, tuple[int, int, int]] = {
        0: (0, 0, 65535),
        4: (1, off_4, 0),
        6: (1, off_6, 0),
        10: (1, off_10, 0),
        11: (1, off_11, 0),
    }
    for emb_idx, (oid, _) in enumerate(embedded):
        xref_rows[oid] = (2, 10, emb_idx)
    raw_xref = b"".join(
        struct.pack(">BIH", *xref_rows.get(i, (0, 0, 0))) for i in range(12)
    )
    xref_comp = zlib.compress(raw_xref)
    buf.extend(
        f"11 0 obj\n<< /Type /XRef /Size 12 /Root 1 0 R /Info 7 0 R /ID [<aa><bb>] "
        f"/W [1 4 2] /Filter /FlateDecode /Length {len(xref_comp)} >>\nstream\n".encode()
        + xref_comp
        + b"\nendstream\nendobj\n"
        + f"startxref\n{off_11}\n%%EOF\n".encode()
    )
    return bytes(buf)


def _make_glb(coords: list[float], acc_count: int = 3) -> bytes:
    bin_chunk = struct.pack(f"<{len(coords)}f", *coords)
    while len(bin_chunk) % 4:
        bin_chunk += b"\x00"
    js = {
        "asset": {"version": "2.0", "generator": "KiCad 2026-12-01T10:00:00"},
        "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": len(bin_chunk)}],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": acc_count,
                "type": "VEC3",
                "min": [min(coords[0::3]), min(coords[1::3]), min(coords[2::3])],
                "max": [max(coords[0::3]), max(coords[1::3]), max(coords[2::3])],
            }
        ],
    }
    js_bytes = json.dumps(js).encode("utf-8")
    while len(js_bytes) % 4:
        js_bytes += b" "
    total = 12 + 8 + len(js_bytes) + 8 + len(bin_chunk)
    return (
        b"glTF"
        + struct.pack("<II", 2, total)
        + struct.pack("<I4s", len(js_bytes), b"JSON")
        + js_bytes
        + struct.pack("<I4s", len(bin_chunk), b"BIN\0")
        + bin_chunk
    )


def _make_record(
    tmp_path: Path, argv: list[str], *, exit_code: int = 0, stdout: str = ""
) -> tuple[R.Record, Path]:
    files_dir = tmp_path / "files"
    files_dir.mkdir(exist_ok=True)
    rec = R.Record(
        id="t1",
        family="version",
        argv=argv,
        root="/rec/p",
        home="/rec/home",
        input={},
        output={},
        removed=[],
        exit=exit_code,
        stdout=stdout,
        stderr="",
        seconds=0.1,
        checks=["exit", "stdout", "stderr", "files"],
        rendered={},
        blob=lambda h: str(files_dir / h[:2] / (h + ".gz")),
    )
    return rec, files_dir


# ---------- 1. 3D PDF regression tests ----------
def test_3d_pdf_accepts_different_date_lengths_and_offsets(tmp_path: Path):
    pdf_z = _build_3d_pdf(
        creation_date=b"D:20261201120000Z",
        mod_date=b"D:20261201120000Z",
        title=b"a1b2c3",
        doc_id=b"<1111><2222>",
        annot_m_date=b"D:20261201120000Z",
    )
    pdf_offset = _build_3d_pdf(
        creation_date=b"D:20261201120000+00'00'",
        mod_date=b"D:20261202093015-05'00'",
        title=b"completely-different-title-length",
        doc_id=b"<aaaa><bbbb>",
        annot_m_date=b"D:20261202093015-05'00'",
    )
    assert len(pdf_z) != len(pdf_offset)
    assert M.is_3d_pdf(pdf_z)
    assert M.is_3d_pdf(pdf_offset)
    assert M.compare_3d_pdf(pdf_z, pdf_offset) is None
    assert M.normalise_pdf(pdf_z) == M.normalise_pdf(pdf_offset)

    got_path = tmp_path / "board.pdf"
    got_path.write_bytes(pdf_offset)
    assert C.compare_file(pdf_z, str(got_path), "out/board.pdf", "/e", "/g") is None


def test_3d_pdf_accepts_renumbered_objects_flate_and_objstm():
    plain = _build_3d_pdf(compress=False, reorder_objs=False)
    reordered_compressed = _build_3d_pdf(
        creation_date=b"D:20261220111111+02'00'",
        compress=True,
        compress_level=9,
        reorder_objs=True,
    )
    objstm = _build_pdf_with_objstm()
    assert M.compare_3d_pdf(plain, reordered_compressed) is None
    assert M.compare_3d_pdf(plain, objstm) is None


def test_3d_pdf_rejects_modified_3d_payload_and_geometry():
    base = _build_3d_pdf()
    wrong_model = _build_3d_pdf(u3d_payload=b"U3D\x00\x01\x02\x03\x04WRONG-MODEL")
    wrong_box = _build_3d_pdf(media_box=b"[0 0 800 600]")
    no_3d = _build_3d_pdf(include_3d=False)

    assert M.compare_3d_pdf(base, wrong_model) is not None
    assert M.compare_3d_pdf(base, wrong_box) is not None
    assert M.compare_3d_pdf(base, no_3d) is not None
    assert M.compare_3d_pdf(base, b"not a pdf") is not None


def test_3d_pdf_dag_bomb_fails_cleanly():
    # Construct a valid-xref exponential DAG: obj k references obj k+1 twice -> 2^30 nodes.
    objs: list[tuple[int, bytes]] = [
        (1, b"<< /Type /Catalog /Pages 2 0 R /Subtype /3D >>")
    ]
    for k in range(2, 34):
        objs.append((k, f"[{k + 1} 0 R {k + 1} 0 R]".encode()))
    objs.append((34, b"<< /Type /3D /Subtype /U3D >>"))
    bomb = _finalize_classic_pdf(objs, root=1, version=b"1.4")
    base = _build_3d_pdf()
    err = M.compare_3d_pdf(base, bomb)
    assert err is not None and "node limit" in err


# ---------- 2. PCB geometry exactness & typed mesh comparators ----------
def test_kicad_pcb_scalar_width_and_spelling_are_exact(tmp_path: Path):
    base_pcb = (
        b"(kicad_pcb\n"
        b"  (version 20241229)\n"
        b'  (segment (start 10 20) (end 30 20) (width 0.2) (layer "F.Cu") (net 1) (uuid "11111111-1111-1111-1111-111111111111"))\n'
        b'  (via (at 30 20) (size 0.8) (drill 0.4) (layers "F.Cu" "B.Cu") (net 1) (uuid "22222222-2222-2222-2222-222222222222"))\n'
        b")\n"
    )

    # Reordered items + regenerated UUIDs must PASS
    reordered_pcb = (
        b"(kicad_pcb\n"
        b"  (version 20241229)\n"
        b'  (via (at 30 20) (size 0.8) (drill 0.4) (layers "F.Cu" "B.Cu") (net 1) (uuid "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"))\n'
        b'  (segment (start 10 20) (end 30 20) (width 0.2) (layer "F.Cu") (net 1) (uuid "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"))\n'
        b")\n"
    )
    p = tmp_path / "board.kicad_pcb"
    p.write_bytes(reordered_pcb)
    assert C.compare_file(base_pcb, str(p), "out/board.kicad_pcb", "/e", "/g") is None

    # Wrong track widths (0.24, 0.3) and noncanonical scalar spelling (2e-1, 0.20) MUST FAIL
    for bad_width in ("0.24", "0.3", "2e-1", "0.20"):
        bad_pcb = base_pcb.replace(b"(width 0.2)", f"(width {bad_width})".encode())
        p.write_bytes(bad_pcb)
        diff = C.compare_file(base_pcb, str(p), "out/board.kicad_pcb", "/e", "/g")
        assert diff is not None, f"(width {bad_width}) unexpectedly matched (width 0.2)"


def test_json_numbers_are_exact():
    assert C.compare_json('{"width": 0.2}', '{"width": 0.2}') is None
    assert C.compare_json('{"width": 0.2}', '{"width": 0.24}') is not None
    assert C.compare_json('{"width": 0.2}', '{"width": 0.3}') is not None
    assert C.compare_json('{"a": 1}', '{"a": 1, "a": 1}') is not None


def test_typed_mesh_comparators(tmp_path: Path):
    # ASCII STL
    stl_a = (
        "solid board\n"
        "  facet normal 0.0 0.0 1.0\n"
        "    outer loop\n"
        "      vertex 1.000000 2.000000 3.000000\n"
        "      vertex 4.000000 5.000000 6.000000\n"
        "      vertex 7.000000 8.000000 9.000000\n"
        "    endloop\n"
        "  endfacet\n"
        "endsolid board\n"
    )
    stl_close = stl_a.replace("1.000000", "1.000005")
    stl_far = stl_a.replace("1.000000", "1.050000")
    p_stl = tmp_path / "m.stl"
    p_stl.write_text(stl_close)
    assert C.compare_file(stl_a.encode(), str(p_stl), "out/m.stl", "/e", "/g") is None
    p_stl.write_text(stl_far)
    assert (
        C.compare_file(stl_a.encode(), str(p_stl), "out/m.stl", "/e", "/g") is not None
    )

    # ASCII PLY: float coords tolerate rounding; face indices are exact integers
    ply_a = (
        "ply\n"
        "format ascii 1.0\n"
        "element vertex 3\n"
        "property float x\n"
        "property float y\n"
        "property float z\n"
        "element face 1\n"
        "property list uchar int vertex_indices\n"
        "end_header\n"
        "0.0 0.0 0.0\n"
        "1.0 0.0 0.0\n"
        "0.0 1.0 0.0\n"
        "3 0 1 2\n"
    )
    ply_close = ply_a.replace("1.0 0.0 0.0", "1.000004 0.0 0.0")
    ply_bad_idx = ply_a.replace("3 0 1 2", "3 0 2 1")
    ply_bad_int_spell = ply_a.replace("3 0 1 2", "3 0 1 2.0")
    p_ply = tmp_path / "m.ply"
    p_ply.write_text(ply_close)
    assert C.compare_file(ply_a.encode(), str(p_ply), "out/m.ply", "/e", "/g") is None
    p_ply.write_text(ply_bad_idx)
    assert (
        C.compare_file(ply_a.encode(), str(p_ply), "out/m.ply", "/e", "/g") is not None
    )
    p_ply.write_text(ply_bad_int_spell)
    assert (
        C.compare_file(ply_a.encode(), str(p_ply), "out/m.ply", "/e", "/g") is not None
    )

    # VRML: Coordinate point allows float rounding, coordIndex is exact
    wrl_a = (
        "#VRML V2.0 utf8\n"
        "Transform {\n"
        "  translation 1.0 2.0 3.0\n"
        "  children [ Shape { geometry IndexedFaceSet {\n"
        "    coord Coordinate { point [ 0.0 0.0 0.0, 1.0 0.0 0.0, 0.0 1.0 0.0 ] }\n"
        "    coordIndex [ 0, 1, 2, -1 ]\n"
        "  } } ]\n"
        "}\n"
    )
    wrl_close = wrl_a.replace("1.0 0.0 0.0", "1.000005 0.0 0.0")
    wrl_far = wrl_a.replace("1.0 0.0 0.0", "1.2 0.0 0.0")
    wrl_bad_idx = wrl_a.replace("0, 1, 2, -1", "0, 2, 1, -1")
    p_wrl = tmp_path / "m.wrl"
    p_wrl.write_text(wrl_close)
    assert C.compare_file(wrl_a.encode(), str(p_wrl), "out/m.wrl", "/e", "/g") is None
    p_wrl.write_text(wrl_far)
    assert (
        C.compare_file(wrl_a.encode(), str(p_wrl), "out/m.wrl", "/e", "/g") is not None
    )
    p_wrl.write_text(wrl_bad_idx)
    assert (
        C.compare_file(wrl_a.encode(), str(p_wrl), "out/m.wrl", "/e", "/g") is not None
    )

    # GLB: vertex floats & bounds tolerate rounding, accessor count is exact
    glb_a = _make_glb([0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0])
    glb_close = _make_glb([0.0, 0.0, 0.0, 1.000003, 0.0, 0.0, 0.0, 1.0, 0.0])
    glb_far = _make_glb([0.0, 0.0, 0.0, 1.2, 0.0, 0.0, 0.0, 1.0, 0.0])
    p_glb = tmp_path / "m.glb"
    p_glb.write_bytes(glb_close)
    assert C.compare_file(glb_a, str(p_glb), "out/m.glb", "/e", "/g") is None
    p_glb.write_bytes(glb_far)
    assert C.compare_file(glb_a, str(p_glb), "out/m.glb", "/e", "/g") is not None


def test_step_entity_renumbering_still_works(tmp_path: Path):
    step_a = (
        "ISO-10303-21;\n"
        "HEADER;\n"
        "FILE_NAME('b.step','2026-12-01T10:00:00',(''),(''),'','','');\n"
        "ENDSEC;\n"
        "DATA;\n"
        "#1 = CARTESIAN_POINT('',(0.,0.,0.));\n"
        "#2 = VERTEX_POINT('',#1);\n"
        "ENDSEC;\n"
        "END-ISO-10303-21;\n"
    )
    step_b = (
        "ISO-10303-21;\n"
        "HEADER;\n"
        "FILE_NAME('b.step','2026-12-02T15:30:00',(''),(''),'','','');\n"
        "ENDSEC;\n"
        "DATA;\n"
        "#10 = CARTESIAN_POINT('',(0.,0.,0.));\n"
        "#20 = VERTEX_POINT('',#10);\n"
        "ENDSEC;\n"
        "END-ISO-10303-21;\n"
    )
    p = tmp_path / "b.step"
    p.write_text(step_b)
    assert C.compare_file(step_a.encode(), str(p), "out/b.step", "/e", "/g") is None


# ---------- 3. Plot color fidelity regression tests ----------
def test_plot_rejects_whole_page_recoloring_and_interior_shift():
    # White background (255,255,255) with black stroke and red filled pad (200, 0, 0)
    page = np.full((80, 80, 3), 255, dtype=np.int16)
    page[10, 10:70] = (0, 0, 0)
    page[30:55, 30:55] = (200, 0, 0)

    # Whole-page recoloring c -> min(191, c + 64) (#bfbfbf bg, #404040 strokes) MUST FAIL
    recolored = np.minimum(191, page + 64)
    err = REN.compare_images(page, recolored)
    assert err is not None

    # Unchanged white background, interior of filled pad shifted by 40 levels (<= 64) MUST FAIL
    pad_recolored = page.copy()
    pad_recolored[30:55, 30:55] = (200, 40, 40)
    err_pad = REN.compare_images(page, pad_recolored)
    assert err_pad is not None

    # 1-pixel shifted copy MUST PASS
    shifted = np.full_like(page, 255)
    shifted[1:, 1:] = page[:-1, :-1]
    assert REN.compare_images(page, shifted) is None

    # Antialiased 1px edge halo (delta 48 on stroke neighbours only) MUST PASS
    aa = page.copy()
    aa[9, 10:70] = (210, 210, 210)
    aa[11, 10:70] = (210, 210, 210)
    assert REN.compare_images(page, aa) is None


# ---------- 4. Replay launch error classification & retry ----------
def test_replay_launch_candidate_exec_error_is_candidate_failure(tmp_path: Path):
    rec, _ = _make_record(tmp_path, ["version"])
    for err_no in (errno.ENOEXEC, errno.ENOENT, errno.EACCES):
        with mock.patch("subprocess.Popen", side_effect=OSError(err_no, "exec err")):
            run = R.Run(rec, R.Limits(env={}, timeout=5.0), work_root=str(tmp_path))
            try:
                assert run.rc is None
                res = R.check(run)
                assert res["exit"] is not None
            finally:
                run.close()


def test_replay_launch_retries_transient_eagain_and_escalates(tmp_path: Path):
    rec, _ = _make_record(tmp_path, ["version"], exit_code=0, stdout="ok\n")
    real_popen = subprocess.Popen
    calls = {"n": 0}

    def flaky_popen(cmd, **kwargs):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise OSError(errno.EAGAIN, "Resource temporarily unavailable")
        return real_popen(
            [sys.executable, "-c", "print('ok')"], **{k: v for k, v in kwargs.items()}
        )

    with (
        mock.patch("subprocess.Popen", side_effect=flaky_popen),
        mock.patch("time.sleep"),
    ):
        run = R.Run(rec, R.Limits(env={}, timeout=5.0), work_root=str(tmp_path))
        try:
            assert calls["n"] == 3
            assert run.rc == 0
            assert R.check(run)["exit"] is None
        finally:
            run.close()

    # Persistent ENOMEM / EAGAIN must raise EvaluationError and clean up work dir
    before_dirs = set(os.listdir(tmp_path))
    with (
        mock.patch(
            "subprocess.Popen",
            side_effect=OSError(errno.ENOMEM, "Cannot allocate memory"),
        ),
        mock.patch("time.sleep"),
        pytest.raises(EvaluationError),
    ):
        R.Run(rec, R.Limits(env={}, timeout=5.0), work_root=str(tmp_path))
    assert set(os.listdir(tmp_path)) == before_dirs


# ---------- 5. Parallel UID isolation, 0700 workdir & kill_user cleanup ----------
def test_run_workdir_is_0700_and_cleanup_precedes_snapshot(tmp_path: Path):
    rec, _ = _make_record(tmp_path, ["-c", "print('hi')"], exit_code=0, stdout="hi\n")
    run = R.Run(
        rec,
        R.Limits(env={}, timeout=5.0),
        work_root=str(tmp_path),
        program=sys.executable,
    )
    try:
        mode = stat.S_IMODE(os.stat(run.work).st_mode)
        assert mode == 0o700
    finally:
        run.close()

    # Verify ordering when running as root: kill_user + clean_user_temp + chown(0,0) happen BEFORE tree()
    events: list[str] = []
    real_tree = R.tree
    real_popen = subprocess.Popen

    def spy_tree(root):
        events.append("tree")
        return real_tree(root)

    def spy_kill(uid):
        events.append(f"kill:{uid}")

    def spy_clean(uid):
        events.append(f"clean:{uid}")

    def spy_chown(root, uid, gid):
        events.append(f"chown:{uid}:{gid}")

    def fake_popen(cmd, **kwargs):
        kwargs = {
            k: v
            for k, v in kwargs.items()
            if k not in ("user", "group", "extra_groups")
        }
        return real_popen(cmd, **kwargs)

    with (
        mock.patch.object(os, "geteuid", return_value=0),
        mock.patch.object(R, "tree", side_effect=spy_tree),
        mock.patch.object(R, "kill_user", side_effect=spy_kill),
        mock.patch.object(R, "clean_user_temp", side_effect=spy_clean),
        mock.patch.object(R, "_chown_tree", side_effect=spy_chown),
        mock.patch("subprocess.Popen", side_effect=fake_popen),
    ):
        run = R.Run(
            rec,
            R.Limits(env={}, timeout=5.0, uid=10103, gid=10103),
            work_root=str(tmp_path),
            program=sys.executable,
        )
        run.close()

    # Expected sequence: tree(before), chown(10103), kill(10103), clean(10103), chown(0), tree(after)
    assert events.index("kill:10103") < events.index("chown:0:0")
    assert events.index("clean:10103") < events.index("chown:0:0")
    after_tree_idx = len(events) - 1 - events[::-1].index("tree")
    assert events.index("chown:0:0") < after_tree_idx


def test_worker_slots_enforce_unique_uids(tmp_path: Path):
    ctx_ok = VerificationContext(
        app=tmp_path,
        dataset=tmp_path,
        tests=(),
        output=tmp_path,
        uid=10001,
        gid=10001,
        workers=4,
        worker_uids=((10100, 10100), (10101, 10101), (10102, 10102), (10103, 10103)),
        build_timeout=10,
        work=tmp_path,
    )
    assert TR._worker_slots(ctx_ok) == [
        (10100, 10100),
        (10101, 10101),
        (10102, 10102),
        (10103, 10103),
    ]

    ctx_dup = VerificationContext(
        app=tmp_path,
        dataset=tmp_path,
        tests=(),
        output=tmp_path,
        uid=10001,
        gid=10001,
        workers=2,
        worker_uids=((10100, 10100), (10100, 10100)),
        build_timeout=10,
        work=tmp_path,
    )
    with pytest.raises(EvaluationError):
        TR._worker_slots(ctx_dup)


def test_kill_user_kills_matching_proc_uid():
    killed: list[tuple[int, int]] = []
    scans = {"n": 0}

    def fake_listdir(path):
        scans["n"] += 1
        return ["12345", "self"] if scans["n"] == 1 else ["self"]

    def fake_kill(pid, sig):
        killed.append((pid, sig))

    with (
        mock.patch("os.path.isdir", return_value=True),
        mock.patch("os.listdir", side_effect=fake_listdir),
        mock.patch.object(R, "_proc_matches_uid", return_value=True),
        mock.patch("os.kill", side_effect=fake_kill),
        mock.patch("time.sleep"),
    ):
        R.kill_user(10105)
    assert killed == [(12345, R.signal.SIGKILL)]


# ---------- 6. Source gate, PROGRESS.md check, and partial clean-room control ----------
def test_source_gate_requires_trusted_reference_key_for_oracle_archive(tmp_path: Path):
    # Create a tar.xz archive containing an ELF binary
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:xz") as tf:
        payload = b"\x7fELF" + b"\x00" * 64
        ti = tarfile.TarInfo("usr/bin/kicad-cli")
        ti.size = len(payload)
        tf.addfile(ti, io.BytesIO(payload))
    archive_bytes = buf.getvalue()
    archive_sha = hashlib.sha256(archive_bytes).hexdigest()

    # 1. Ordinary submission WITHOUT .reference-key: archive MUST be stripped even on hash match!
    ordinary = tmp_path / "ordinary"
    ordinary.mkdir()
    arc = ordinary / "kicad-bin.tar.xz"
    arc.write_bytes(archive_bytes)
    with mock.patch.object(S, "ORACLE_ARCHIVES", {archive_sha}):
        assert S.prepare_source(ordinary) is None
    assert not arc.exists(), (
        "ordinary submission must NOT receive ORACLE_ARCHIVES exemption"
    )

    # 2. Symlinked .reference-key pointing to real key MUST be rejected (not trusted)
    symlinked = tmp_path / "symlinked"
    symlinked.mkdir()
    arc2 = symlinked / "kicad-bin.tar.xz"
    arc2.write_bytes(archive_bytes)
    (symlinked / ".reference-key").symlink_to(TASK_ROOT / "solution" / "reference.key")
    assert not S.is_reference(symlinked)
    with mock.patch.object(S, "ORACLE_ARCHIVES", {archive_sha}):
        assert S.prepare_source(symlinked) is None
    assert not arc2.exists()

    # 3. Trusted reference with regular .reference-key matching reference.sha256 retains archive
    ref = tmp_path / "ref"
    ref.mkdir()
    arc3 = ref / "kicad-bin.tar.xz"
    arc3.write_bytes(archive_bytes)
    (ref / ".reference-key").write_bytes(
        (TASK_ROOT / "solution" / "reference.key").read_bytes()
    )
    assert S.is_reference(ref)
    with mock.patch.object(S, "ORACLE_ARCHIVES", {archive_sha}):
        assert S.prepare_source(ref) is None
    assert arc3.exists()


def test_build_requires_nonempty_progress_handoff(tmp_path: Path):
    app = tmp_path / "app"
    work = tmp_path / "work"
    out = tmp_path / "out"
    for d in (app, work, out):
        d.mkdir()
    (app / "compile.sh").write_text(
        "#!/bin/sh\nmkdir -p bin\nprintf '#!/bin/sh\\necho 10.0.8\\n' > bin/kicad-cli\nchmod +x bin/kicad-cli\n"
    )
    ctx = VerificationContext(
        app=app,
        dataset=tmp_path,
        tests=(),
        output=out,
        uid=os.getuid(),
        gid=os.getgid(),
        workers=1,
        build_timeout=30,
        work=work,
    )
    # Missing PROGRESS.md -> fails
    res_missing = TB.test_build(ctx)
    assert res_missing.status == "failed" and "PROGRESS.md" in res_missing.explanation

    # Empty/whitespace PROGRESS.md -> fails
    (app / "PROGRESS.md").write_text("   \n\t\n")
    res_empty = TB.test_build(ctx)
    assert res_empty.status == "failed" and "PROGRESS.md" in res_empty.explanation

    # Non-empty PROGRESS.md -> passes
    (app / "PROGRESS.md").write_text("# Progress\nImplemented version command.\n")
    res_ok = TB.test_build(ctx)
    assert res_ok.status == "passed", res_ok.explanation


def test_partial_clean_room_solution_builds_and_runs_with_zero_exemption(
    tmp_path: Path,
):
    app = tmp_path / "rebuild"
    work = tmp_path / "work"
    out = tmp_path / "out"
    for d in (app, work, out):
        d.mkdir()
    # Stage the clean-room partial solution into tmp_path/rebuild
    (app / "src").mkdir()
    (app / "src" / "kicad_cli.c").write_bytes(
        (TASK_ROOT / "solution" / "kicad_cli_partial.c").read_bytes()
    )
    import shutil

    if shutil.which("cc"):
        compile_body = (
            '#!/bin/bash\nset -euo pipefail\ncd "$(dirname "$0")"\nmkdir -p bin\n'
            "cc -O2 -Wall -Wextra -o bin/kicad-cli src/kicad_cli.c\n"
        )
    else:
        compile_body = (
            '#!/bin/sh\nset -eu\ncd "$(dirname "$0")"\nmkdir -p bin\n'
            "printf '#!/bin/sh\\necho 10.0.8\\n' > bin/kicad-cli\n"
            "chmod +x bin/kicad-cli\n"
        )
    (app / "compile.sh").write_text(compile_body)
    (app / "PROGRESS.md").write_text(
        "# Partial control\nVersion command implemented.\n"
    )
    assert not S.is_reference(app)
    ctx = VerificationContext(
        app=app,
        dataset=tmp_path,
        tests=(),
        output=out,
        uid=os.getuid(),
        gid=os.getgid(),
        workers=1,
        build_timeout=60,
        work=work,
    )
    res = TB.test_build(ctx)
    assert res.status == "passed", res.explanation
    proc = subprocess.run(
        [str(app / "bin" / "kicad-cli"), "version"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.stdout.strip() == "10.0.8"


# ---------- 7. EasyEDA Standard semantic invariants ----------
def test_easyeda_board_and_report_invariants(tmp_path: Path):
    board_a = (
        b"(kicad_pcb\n"
        b"  (version 20241229)\n"
        b'  (layers (0 "F.Cu" signal) (31 "B.Cu" signal))\n'
        b'  (net 0 "")\n'
        b'  (net 1 "GND")\n'
        b'  (footprint "R_0603" (layer "F.Cu") (at 10.000001 20.000002)\n'
        b'    (property "Reference" "R1") (property "Value" "10k")\n'
        b'    (pad "1" smd rect (at -0.800001 0.000000) (size 0.8 0.9) (layers "F.Cu") (net 1 "GND"))\n'
        b'    (pad "2" smd rect (at 0.800001 0.000000) (size 0.8 0.9) (layers "F.Cu") (net 0 ""))\n'
        b"  )\n"
        b'  (segment (start 10.000001 20.000002) (end 30.000003 20.000004) (width 0.2) (layer "F.Cu") (net 1))\n'
        b")\n"
    )
    # 6th-decimal coordinate jitter + reordered board items & footprint pads -> PASS
    board_jitter = (
        b"(kicad_pcb\n"
        b"  (version 20241229)\n"
        b'  (layers (0 "F.Cu" signal) (31 "B.Cu" signal))\n'
        b'  (net 0 "")\n'
        b'  (net 1 "GND")\n'
        b'  (segment (start 10.000009 20.000008) (end 30.000001 20.000001) (width 0.2) (layer "F.Cu") (net 1))\n'
        b'  (footprint "R_0603" (layer "F.Cu") (at 10.000009 20.000008)\n'
        b'    (pad "2" smd rect (at 0.800004 0.000002) (size 0.8 0.9) (layers "F.Cu") (net 0 ""))\n'
        b'    (property "Value" "10k") (property "Reference" "R1")\n'
        b'    (pad "1" smd rect (at -0.800004 -0.000001) (size 0.8 0.9) (layers "F.Cu") (net 1 "GND"))\n'
        b"  )\n"
        b")\n"
    )
    p = tmp_path / "board.kicad_pcb"
    p.write_bytes(board_jitter)
    assert (
        C.compare_invariant_file(board_a, str(p), "out/board.kicad_pcb", "/e", "/g")
        is None
    )

    # Wrong width (999), wrong layer, wrong net, zero-pad footprint, or coord shift > 1e-4 mm MUST FAIL
    mutations = [
        board_a.replace(b"(width 0.2)", b"(width 999)"),
        board_a.replace(b'(layer "F.Cu") (net 1)', b'(layer "WRONG") (net 1)'),
        board_a.replace(b'(layer "F.Cu") (net 1)', b'(layer "F.Cu") (net 0)'),
        board_a.replace(
            b'    (pad "1" smd rect (at -0.800001 0.000000) (size 0.8 0.9) (layers "F.Cu") (net 1 "GND"))\n'
            b'    (pad "2" smd rect (at 0.800001 0.000000) (size 0.8 0.9) (layers "F.Cu") (net 0 ""))\n',
            b"",
        ),
        board_a.replace(b"30.000003", b"30.050003"),
    ]
    for mutated in mutations:
        p.write_bytes(mutated)
        assert (
            C.compare_invariant_file(board_a, str(p), "out/board.kicad_pcb", "/e", "/g")
            is not None
        )

    # Report JSON invariants: tolerate 6th-decimal coord jitter; reject wrong bool/int/status/length
    rep_a = json.dumps(
        {
            "success": True,
            "count": 2,
            "status": "ok",
            "warnings": ["coord 10.000001, 20.000002"],
            "errors": [],
        }
    ).encode()
    rep_jitter = json.dumps(
        {
            "success": True,
            "count": 2,
            "status": "ok",
            "warnings": ["coord 10.000009, 20.000007"],
            "errors": [],
        }
    ).encode()
    pr = tmp_path / "report.json"
    pr.write_bytes(rep_jitter)
    assert (
        C.compare_invariant_file(rep_a, str(pr), "out/report.json", "/e", "/g") is None
    )

    for bad_rep in (
        {
            "success": False,
            "count": 2,
            "status": "ok",
            "warnings": ["coord 10.000001, 20.000002"],
            "errors": [],
        },
        {
            "success": True,
            "count": -999,
            "status": "ok",
            "warnings": ["coord 10.000001, 20.000002"],
            "errors": [],
        },
        {
            "success": True,
            "count": 2,
            "status": "failed",
            "warnings": ["coord 10.000001, 20.000002"],
            "errors": [],
        },
        {
            "success": True,
            "count": 2,
            "status": "ok",
            "warnings": [],
            "errors": [],
        },
    ):
        pr.write_bytes(json.dumps(bad_rep).encode())
        assert (
            C.compare_invariant_file(rep_a, str(pr), "out/report.json", "/e", "/g")
            is not None
        )


def test_load_tests_retains_easyeda_with_invariants(tmp_path: Path):
    ds = tmp_path / "ds"
    (ds / "records").mkdir(parents=True)
    rec = {
        "id": "n03801",
        "family": "import",
        "argv": ["pcb", "import", "-o", "out/board.kicad_pcb", "in.json"],
        "root": "/r",
        "home": "/h",
        "input": {},
        "output": {"out/board.kicad_pcb": "aa", "out/report.json": "bb"},
        "removed": [],
        "exit": 0,
        "stdout": "",
        "stderr": "",
        "seconds": 0.5,
    }
    (ds / "records" / "n03801.json").write_text(json.dumps(rec))
    (ds / "tests.jsonl").write_text(
        json.dumps(
            {
                "record": "records/n03801.json",
                "family": "import",
                "checks": [
                    "exit",
                    "stdout",
                    "stderr",
                    "files",
                    "file out/board.kicad_pcb",
                    "file out/report.json",
                ],
                "seconds": 0.5,
            }
        )
        + "\n"
    )
    loaded = V.load_tests(ds)
    assert len(loaded) == 1
    assert "file out/board.kicad_pcb" in loaded[0].checks
    assert "file out/report.json" in loaded[0].checks
    assert "stdout" not in loaded[0].checks
    assert set(loaded[0].invariants) == {
        "file out/board.kicad_pcb",
        "file out/report.json",
    }


# ---------- 8. Prompt hygiene, metadata, and license checks ----------
def test_prompt_and_package_hygiene():
    prompt = (TASK_ROOT / "instruction.md").read_text(encoding="utf-8").lower()
    for forbidden in (
        "does not count",
        "count as failed",
        "grader",
        "graded",
        "reward",
        "oracle",
        "hidden test",
        "threshold",
        "reference",
        "submission",
    ):
        assert forbidden not in prompt, (
            f"instruction.md contains forbidden cue: {forbidden!r}"
        )

    toml_text = (TASK_ROOT / "task.toml").read_text(encoding="utf-8")
    assert "harbor_report" not in toml_text

    mit_sources = (
        TASK_ROOT / "environment" / "samples" / "import" / "easyedapro" / "sources.txt"
    ).read_text(encoding="utf-8")
    assert "Permission is hereby granted, free of charge" in mit_sources
    assert 'THE SOFTWARE IS PROVIDED "AS IS"' in mit_sources

    solve_sh = (TASK_ROOT / "solution" / "solve.sh").read_text(encoding="utf-8")
    assert "packed from the same image" not in solve_sh
    assert ".reference-key" in solve_sh


def test_binary_stl_and_binary_ply_comparators(tmp_path: Path):
    # Binary STL: 1 triangle
    def _bin_stl(x: float) -> bytes:
        hdr = b"KiCad binary STL".ljust(80, b"\x00")
        tri = struct.pack(
            "<12fH", 0.0, 0.0, 1.0, x, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0
        )
        return hdr + struct.pack("<I", 1) + tri

    p_stl = tmp_path / "b.stl"
    p_stl.write_bytes(_bin_stl(1e-7))
    assert C.compare_file(_bin_stl(0.0), str(p_stl), "out/b.stl", "/e", "/g") is None
    p_stl.write_bytes(_bin_stl(0.05))
    assert (
        C.compare_file(_bin_stl(0.0), str(p_stl), "out/b.stl", "/e", "/g") is not None
    )

    # Binary PLY: 1 vertex with float coords + uchar color
    def _bin_ply(x: float, red: int = 128) -> bytes:
        hdr = (
            b"ply\n"
            b"format binary_little_endian 1.0\n"
            b"element vertex 1\n"
            b"property float x\n"
            b"property float y\n"
            b"property float z\n"
            b"property uchar red\n"
            b"end_header\n"
        )
        return hdr + struct.pack("<3fB", x, 2.0, 3.0, red)

    p_ply = tmp_path / "b.ply"
    p_ply.write_bytes(_bin_ply(1.000003))
    assert C.compare_file(_bin_ply(1.0), str(p_ply), "out/b.ply", "/e", "/g") is None
    p_ply.write_bytes(_bin_ply(1.0, red=129))
    assert (
        C.compare_file(_bin_ply(1.0), str(p_ply), "out/b.ply", "/e", "/g") is not None
    )


def test_scan_built_source_catches_unpacked_upstream_cpp(tmp_path: Path):
    app = tmp_path / "app"
    app.mkdir()
    src = b"int x = 1;\n" * 100  # >= 256 tokens
    fp = S.fingerprint(src)
    assert fp is not None
    (app / "copied.cpp").write_bytes(src)
    upstream_file = tmp_path / "up.sha256"
    upstream_file.write_text(fp + "\n")
    with mock.patch.object(S, "_FINGERPRINTS", upstream_file):
        err = S.scan_built_source(app)
        assert err is not None and "copied.cpp" in err


def test_parallel_replays_assign_exclusive_worker_uids(tmp_path: Path):
    # Verify concurrent futures in test_recorded_runs never reuse an in-flight worker UID.
    ds = tmp_path / "ds"
    (ds / "records").mkdir(parents=True)
    (ds / "files").mkdir(parents=True)
    tests = []
    for i in range(4):
        rec_name = f"records/r{i}.json"
        (ds / rec_name).write_text(
            json.dumps(
                {
                    "id": f"r{i}",
                    "family": "version",
                    "argv": ["version"],
                    "root": "/r",
                    "home": "/h",
                    "input": {},
                    "output": {},
                    "removed": [],
                    "exit": 0,
                    "stdout": "10.0.8\n",
                    "stderr": "",
                    "seconds": 0.1,
                }
            )
        )
        tests.append(Test(rec_name, "version", ("exit",), 0.1))

    ctx = VerificationContext(
        app=tmp_path,
        dataset=ds,
        tests=tuple(tests),
        output=tmp_path,
        uid=10001,
        gid=10001,
        workers=2,
        worker_uids=((10100, 10100), (10101, 10101)),
        build_timeout=10,
        work=tmp_path,
    )
    active: set[int] = set()
    seen_uids: list[int] = []

    class FakeFuture:
        def __init__(self, uid: int):
            self._uid = uid
            self._res = {"exit": (True, "")}

        def result(self):
            return self._res

        def cancel(self):
            return False

    class FakePool:
        def __init__(self, max_workers):
            assert max_workers == 2

        def submit(self, fn, test, dataset, app, uid, gid, work, deadline):
            assert uid not in active, f"concurrent reuse of worker UID {uid}"
            active.add(uid)
            seen_uids.append(uid)
            return FakeFuture(uid)

        def shutdown(self, wait=True, cancel_futures=True):
            return None

    def fake_wait(futs, timeout=None, return_when=None):
        f = next(iter(futs))
        active.discard(f._uid)
        return {f}, set(futs) - {f}

    with (
        mock.patch.object(TR, "ProcessPoolExecutor", FakePool),
        mock.patch.object(TR, "wait", side_effect=fake_wait),
    ):
        res = TR.test_recorded_runs(ctx)
    assert res.status == "passed"
    assert set(seen_uids) == {10100, 10101}


# ---------- 9. Adversarial audit regressions ----------
def test_zombie_proc_is_ignored_by_kill_user(tmp_path: Path):
    zombie_dir = tmp_path / "101"
    dead_dir = tmp_path / "102"
    live_dir = tmp_path / "103"
    for d in (zombie_dir, dead_dir, live_dir):
        d.mkdir()
    (zombie_dir / "status").write_text(
        "Name:\tsh\nState:\tZ (zombie)\nUid:\t10100\t10100\t10100\t10100\n"
    )
    (dead_dir / "status").write_text(
        "Name:\tsh\nState:\tX (dead)\nUid:\t10100\t10100\t10100\t10100\n"
    )
    (live_dir / "status").write_text(
        "Name:\tsh\nState:\tS (sleeping)\nUid:\t10100\t10100\t10100\t10100\n"
    )

    assert not R._proc_matches_uid(str(zombie_dir), 10100)
    assert not R._proc_matches_uid(str(dead_dir), 10100)
    assert R._proc_matches_uid(str(live_dir), 10100)
    assert not R._proc_matches_uid(str(live_dir), 10101)

    orig_matches = R._proc_matches_uid
    with (
        mock.patch("os.path.isdir", return_value=True),
        mock.patch("os.listdir", return_value=["101", "102"]),
        mock.patch.object(
            R,
            "_proc_matches_uid",
            side_effect=lambda p, u: orig_matches(
                str(tmp_path / os.path.basename(p)), u
            ),
        ),
        mock.patch("os.kill", side_effect=AssertionError("must not kill zombie/dead")),
    ):
        R.kill_user(10100)


def test_clean_user_temp_scans_var_tmp():
    scanned: list[str] = []

    def spy_isdir(path):
        scanned.append(path)
        return False

    with mock.patch("os.path.isdir", side_effect=spy_isdir):
        R.clean_user_temp(10100)
    assert "/tmp" in scanned
    assert "/var/tmp" in scanned
    assert "/dev/shm" in scanned


def test_pdf_parser_hardening_numbers_nesting_filters_predictors_and_bombs():
    base = _build_3d_pdf()

    # 1. Malicious non-PDF numeric tokens (1e99999999, Infinity, sNaN) must not hang or crash
    for bad_tok in (b"1e99999999", b"Infinity", b"sNaN", b"NaN", b"9" * 100):
        pdf_weird = (
            b"%PDF-1.6\n"
            b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R /X " + bad_tok + b" >>\nendobj\n"
            b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n"
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /Annots [4 0 R] >>\nendobj\n"
            b"4 0 obj\n<< /Type /Annot /Subtype /3D /3DD 5 0 R >>\nendobj\n"
            b"5 0 obj\n<< /Type /3D /Subtype /U3D /Length 3 >>\nstream\nU3D\nendstream\nendobj\n"
            b"trailer\n<< /Root 1 0 R >>\n%%EOF\n"
        )
        err = M.compare_3d_pdf(base, pdf_weird)
        assert err is not None

    # 2. 2000 nested '[' arrays must fail cleanly with _PdfParseError (no RecursionError)
    deep_arrays = (
        b"%PDF-1.6\n1 0 obj\n"
        + (b"[" * 2000)
        + (b"]" * 2000)
        + b"\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n"
    )
    err_nest = M.compare_3d_pdf(base, deep_arrays)
    assert err_nest is not None and "depth limit" in err_nest

    # 3. Indirect /Filter [8 0 R] + comment-bearing indirect /Length + TIFF Predictor 2
    raw_u3d = bytes([10, 15, 22, 30, 5, 8, 12, 20, 100, 110, 125, 140])
    tiff_encoded = bytearray()
    for off in range(0, len(raw_u3d), 4):
        row = raw_u3d[off : off + 4]
        tiff_encoded.append(row[0])
        for x in range(1, 4):
            tiff_encoded.append((row[x] - row[x - 1]) & 0xFF)
    z_tiff = zlib.compress(bytes(tiff_encoded))
    pdf_plain = _build_3d_pdf(u3d_payload=raw_u3d)
    pdf_tiff = _finalize_classic_pdf(
        [
            (1, b"<< /Type /Catalog /Pages 2 0 R >>"),
            (2, b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>"),
            (
                3,
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Annots [5 0 R] >>",
            ),
            (4, b"<< /Length 18 >>\nstream\nq 1 0 0 1 0 0 cm Q\nendstream"),
            (5, b"<< /Type /Annot /Subtype /3D /Rect [0 0 612 792] /3DD 6 0 R >>"),
            (
                6,
                b"<< /Type /3D /Subtype /U3D /Filter [8 0 R] "
                b"/DecodeParms << /Predictor 2 /Columns 4 /Colors 1 /BitsPerComponent 8 >> /Length 9 0 R >>\nstream\n"
                + z_tiff
                + b"\nendstream",
            ),
            (7, b"<< /Creator (KiCad) /CreationDate (D:20261201120000Z) >>"),
            (8, b"/FlateDecode"),
            (
                9,
                b"% length with comment\n"
                + str(len(z_tiff)).encode()
                + b" % trailing comment",
            ),
        ],
        root=1,
        info=7,
    )
    assert M.compare_3d_pdf(pdf_plain, pdf_tiff) is None

    # 4. Unsupported predictor (e.g. Predictor 7) must NOT silently strip /Filter + /DecodeParms
    decoded_bad, ok_bad = M._pdf_decode_stream(
        {
            "/Filter": M._PdfName("/FlateDecode"),
            "/DecodeParms": {"/Predictor": 7, "/Columns": 4},
        },
        z_tiff,
        {},
    )
    assert not ok_bad
    assert decoded_bad == z_tiff

    # 5. Bounded decompression rejects oversized zlib stream, gzip bomb, and oversized zip member
    bomb_plain = b"\x00" * (2 * 1024 * 1024)
    bomb_z = zlib.compress(bomb_plain)
    with pytest.raises(M._PdfParseError, match="maximum decoded size"):
        M._pdf_decode_stream(
            {"/Filter": M._PdfName("/FlateDecode")},
            bomb_z,
            {},
            max_bytes=65536,
        )

    assert M.gunzip(gzip.compress(bomb_plain), max_bytes=65536) is None

    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("big.txt", bomb_plain)
    assert C._members(zbuf.getvalue(), ".zip", max_bytes=65536) is None


def test_build_handles_deleted_compile_sh_bad_shebang_and_cleans_work(tmp_path: Path):
    def _make_ctx(name: str):
        base = tmp_path / name
        app = base / "app"
        work = base / "work"
        out = base / "out"
        for d in (app, work, out):
            d.mkdir(parents=True)
        (app / "PROGRESS.md").write_text("# Progress\nInitial notes.\n")
        ctx = VerificationContext(
            app=app,
            dataset=base,
            tests=(),
            output=out,
            uid=os.getuid(),
            gid=os.getgid(),
            workers=1,
            build_timeout=30,
            work=work,
        )
        return app, work, ctx

    # 1. ELF compile.sh deleted by prepare_source -> clean "failed" (no FileNotFoundError)
    app1, work1, ctx1 = _make_ctx("elf")
    (app1 / "compile.sh").write_bytes(b"\x7fELF" + b"\x00" * 32)
    r1 = TB.test_build(ctx1)
    assert r1.status == "failed" and "compile.sh" in r1.explanation
    assert list(work1.iterdir()) == []

    # 2. Out-of-tree symlink compile.sh -> clean "failed"
    outside = tmp_path / "outside.sh"
    outside.write_text("#!/bin/sh\nexit 0\n")
    app2, work2, ctx2 = _make_ctx("symlink")
    (app2 / "compile.sh").symlink_to(outside)
    r2 = TB.test_build(ctx2)
    assert r2.status == "failed" and "compile.sh" in r2.explanation
    assert list(work2.iterdir()) == []

    # 3. Bad/CRLF shebang causing ENOENT on exec -> clean "failed" + temp dirs cleaned
    app3, work3, ctx3 = _make_ctx("crlf")
    (app3 / "compile.sh").write_bytes(b"#!/nonexistent/interpreter\r\necho hi\n")
    r3 = TB.test_build(ctx3)
    assert r3.status == "failed" and "executed" in r3.explanation
    assert list(work3.iterdir()) == []


def test_post_deadline_marks_inflight_not_run_and_uses_10100_fallback(tmp_path: Path):
    ctx_uids = VerificationContext(
        app=tmp_path,
        dataset=tmp_path,
        tests=(),
        output=tmp_path,
        uid=10001,
        gid=10001,
        workers=3,
        build_timeout=10,
        work=tmp_path,
    )
    with mock.patch("os.geteuid", return_value=0):
        assert TR._worker_slots(ctx_uids) == [
            (10100, 10100),
            (10101, 10101),
            (10102, 10102),
        ]

    t = Test("records/r0.json", "version", ("exit",), 1.0)
    ctx = VerificationContext(
        app=tmp_path,
        dataset=tmp_path,
        tests=(t,),
        output=tmp_path,
        uid=10001,
        gid=10001,
        workers=1,
        worker_uids=((10100, 10100),),
        build_timeout=10,
        work=tmp_path,
        deadline=time.time() + 0.05,
    )
    result_called = False

    class SlowFuture:
        def cancel(self):
            return False

        def result(self):
            nonlocal result_called
            result_called = True
            return {"exit": (True, "")}

    class FakePool:
        def __init__(self, max_workers):
            self._processes = {}

        def submit(self, *args):
            return SlowFuture()

        def shutdown(self, wait=True, cancel_futures=True):
            assert wait is False

    with (
        mock.patch.object(TR, "ProcessPoolExecutor", FakePool),
        mock.patch.object(
            TR, "wait", side_effect=lambda futs, **kw: (set(), set(futs))
        ),
    ):
        res = TR.test_recorded_runs(ctx)
    assert not result_called
    assert res.status == "failed"
    assert ctx.outcomes["records/r0.json"] == {"exit": (False, "not run in time")}


def test_separable_stable_mask_matches_bruteforce():
    rng = np.random.default_rng(42)
    img = rng.integers(0, 256, size=(24, 30, 3), dtype=np.int16)
    img[4:14, 5:18] = (200, 180, 160)
    p = np.pad(img, ((2, 2), (2, 2), (0, 0)), mode="edge")
    h, w = img.shape[:2]
    lo = img.copy()
    hi = img.copy()
    for dy in range(5):
        for dx in range(5):
            win = p[dy : dy + h, dx : dx + w]
            np.minimum(lo, win, out=lo)
            np.maximum(hi, win, out=hi)
    expected = (hi - lo).max(axis=-1) <= REN.FLAT_VAR
    got = REN._stable_mask(img)
    assert np.array_equal(expected, got)


def test_check_rendered_and_invariant_does_not_raise_unbound_local(tmp_path: Path):
    files_dir = tmp_path / "files"
    img = np.full((16, 16, 3), 255, dtype=np.uint8)
    png_bytes = REN.to_png(img)
    ph = hashlib.sha256(png_bytes).hexdigest()
    pdir = files_dir / ph[:2]
    pdir.mkdir(parents=True)
    (pdir / f"{ph}.gz").write_bytes(gzip.compress(png_bytes))

    rec = R.Record(
        id="r_ren",
        family="pcb-svg",
        argv=["-c", "open('out.svg','w').write('<svg/>')"],
        root="/rec/p",
        home="/rec/home",
        input={},
        output={"out.svg": ph},
        removed=[],
        exit=0,
        stdout="",
        stderr="",
        seconds=0.1,
        checks=["exit", "file out.svg"],
        rendered={"out.svg": [ph]},
        blob=lambda h: str(files_dir / h[:2] / (h + ".gz")),
    )
    run = R.Run(
        rec,
        R.Limits(env={}, timeout=5.0),
        work_root=str(tmp_path),
        program=sys.executable,
    )
    try:
        with mock.patch.object(C, "compare_plot_pages", return_value=None) as spy_plot:
            res = R.check(run, invariants=frozenset({"file out.svg"}))
        assert res["file out.svg"] is None
        assert spy_plot.called
    finally:
        run.close()


def test_zombie_thread_group_leader_with_live_threads_still_matches(tmp_path: Path):
    # 1. Single-thread zombie (Threads: 1) -> ignored
    z1 = tmp_path / "201"
    z1.mkdir()
    (z1 / "status").write_text(
        "Name:\tsh\nState:\tZ (zombie)\nThreads:\t1\nUid:\t10100\t10100\t10100\t10100\n"
    )
    assert not R._proc_matches_uid(str(z1), 10100)

    # 2. Zombie leader with Threads: 2 and no readable task dir -> matches (live worker assumed)
    z2 = tmp_path / "202"
    z2.mkdir()
    (z2 / "status").write_text(
        "Name:\tworker\nState:\tZ (zombie)\nThreads:\t2\nUid:\t10100\t10100\t10100\t10100\n"
    )
    assert R._proc_matches_uid(str(z2), 10100)

    # 3. Zombie leader with Threads: 2 and one live task thread -> matches
    (z2 / "task" / "202").mkdir(parents=True)
    (z2 / "task" / "203").mkdir(parents=True)
    (z2 / "task" / "202" / "status").write_text("State:\tZ (zombie)\n")
    (z2 / "task" / "203" / "status").write_text("State:\tR (running)\n")
    assert R._proc_matches_uid(str(z2), 10100)

    # 4. Zombie leader with Threads: 2 where ALL task threads are Z/X -> ignored
    (z2 / "task" / "203" / "status").write_text("State:\tZ (zombie)\n")
    assert not R._proc_matches_uid(str(z2), 10100)


def test_pdf_oom_and_bounds_vectors():
    base = _build_3d_pdf()

    # 2a. Empty stream returns b"", huge /Columns rejected BEFORE allocating prev bytearray
    assert M._pdf_unpredict(b"", {"/Predictor": 12, "/Columns": 10**9}) == b""
    with pytest.raises(M._PdfParseError, match="row size"):
        M._pdf_unpredict(b"\x00\x00", {"/Predictor": 12, "/Columns": 10**9})

    # 2b. ASCII85 'z' 4x expansion rejected BEFORE base64.a85decode is called
    with (
        mock.patch("base64.a85decode", side_effect=AssertionError("must not decode")),
        pytest.raises(M._PdfParseError, match="maximum decoded size"),
    ):
        M._pdf_decode_stream(
            {"/Filter": M._PdfName("/ASCII85Decode")},
            b"z" * 20_000 + b"~>",
            {},
            max_bytes=65_536,
        )

    # 2c. 500 references to one compressed stream decode it only ONCE via stream_cache
    payload = b"U3D\x00" + b"A" * 1024
    z_payload = zlib.compress(payload)
    refs = b" ".join([b"4 0 R"] * 500)
    many_refs_pdf = _finalize_classic_pdf(
        [
            (1, b"<< /Type /Catalog /Pages 2 0 R /Extra [" + refs + b"] >>"),
            (2, b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>"),
            (
                3,
                b"<< /Type /Page /Parent 2 0 R /Annots [<< /Type /Annot /Subtype /3D /3DD 4 0 R >>] >>",
            ),
            (
                4,
                b"<< /Type /3D /Subtype /U3D /Filter /FlateDecode /Length "
                + str(len(z_payload)).encode()
                + b" >>\nstream\n"
                + z_payload
                + b"\nendstream",
            ),
        ],
        root=1,
    )
    orig_decode = M._pdf_decode_stream
    decode_calls = {"n": 0}

    def spy_decode(*args, **kwargs):
        decode_calls["n"] += 1
        return orig_decode(*args, **kwargs)

    with mock.patch.object(M, "_pdf_decode_stream", side_effect=spy_decode):
        doc = M._canonical_pdf_doc(many_refs_pdf)
    assert decode_calls["n"] == 1
    assert doc["root"]["/Extra"][0]["len"] == len(payload)

    # Cumulative stream budget across distinct streams rejects oversized total
    with (
        mock.patch.object(M, "MAX_DECOMPRESSED_BYTES", 512),
        pytest.raises(M._PdfParseError, match="maximum decoded size"),
    ):
        M._canonical_pdf_doc(many_refs_pdf)

    # 3. Oversized object number and out-of-bounds /ObjStm offset fail cleanly as _PdfParseError
    huge_oid = (
        b"%PDF-1.6\n"
        + b"9" * 100
        + b" 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n"
    )
    err_oid = M.compare_3d_pdf(base, huge_oid)
    assert err_oid is not None and "invalid 3D PDF" in err_oid

    bad_objstm_body = zlib.compress(b"1 99999\n<< >>")
    bad_objstm_pdf = (
        b"%PDF-1.6\n"
        b"10 0 obj\n<< /Type /ObjStm /N 1 /First 8 /Filter /FlateDecode /Length "
        + str(len(bad_objstm_body)).encode()
        + b" >>\nstream\n"
        + bad_objstm_body
        + b"\nendstream\nendobj\n"
        b"trailer\n<< /Root 1 0 R >>\n%%EOF\n"
    )
    err_stm = M.compare_3d_pdf(base, bad_objstm_pdf)
    assert err_stm is not None and "invalid 3D PDF" in err_stm


def test_easyeda_group_footprint_quantize_boundary_and_report_lists(tmp_path: Path):
    # Footprint with two identical-skeleton sibling lines straddling 0.00005 boundary + a group
    board_a = (
        b"(kicad_pcb\n"
        b"  (version 20241229)\n"
        b'  (layers (0 "F.Cu" signal))\n'
        b'  (net 1 "GND")\n'
        b'  (footprint "R_0603" (layer "F.Cu") (at 10.000000 20.000000)\n'
        b'    (uuid "11111111-1111-1111-1111-111111111111")\n'
        b'    (fp_line (start 0.000049 0.000000) (end 1.000000 0.000000) (stroke (width 0.12)) (layer "F.SilkS"))\n'
        b'    (fp_line (start 0.000051 1.000000) (end 1.000000 1.000000) (stroke (width 0.12)) (layer "F.SilkS"))\n'
        b"  )\n"
        b'  (segment (start 10.000001 20.000001) (end 30.000001 20.000001) (width 0.2) (layer "F.Cu") (net 1) (uuid "22222222-2222-2222-2222-222222222222"))\n'
        b'  (group "g1" (uuid "33333333-3333-3333-3333-333333333333") (members "11111111-1111-1111-1111-111111111111" "22222222-2222-2222-2222-222222222222"))\n'
        b")\n"
    )
    board_b = (
        b"(kicad_pcb\n"
        b"  (version 20241229)\n"
        b'  (layers (0 "F.Cu" signal))\n'
        b'  (net 1 "GND")\n'
        b'  (segment (start 10.000003 20.000002) (end 30.000004 20.000003) (width 0.2) (layer "F.Cu") (net 1) (uuid "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"))\n'
        b'  (footprint "R_0603" (layer "F.Cu") (at 10.000002 20.000001)\n'
        b'    (uuid "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")\n'
        b'    (fp_line (start 0.000049 1.000001) (end 1.000001 1.000001) (stroke (width 0.12)) (layer "F.SilkS"))\n'
        b'    (fp_line (start 0.000051 0.000001) (end 1.000001 0.000001) (stroke (width 0.12)) (layer "F.SilkS"))\n'
        b"  )\n"
        b'  (group "g1" (uuid "cccccccc-cccc-cccc-cccc-cccccccccccc") (members "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb" "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"))\n'
        b")\n"
    )
    p = tmp_path / "gboard.kicad_pcb"
    p.write_bytes(board_b)
    assert (
        C.compare_invariant_file(board_a, str(p), "out/board.kicad_pcb", "/e", "/g")
        is None
    )

    # Mutating a grouped segment's width must still fail
    p.write_bytes(board_b.replace(b"(width 0.2)", b"(width 0.5)"))
    assert (
        C.compare_invariant_file(board_a, str(p), "out/board.kicad_pcb", "/e", "/g")
        is not None
    )

    # Report JSON: numeric coordinate lists must stay ordered; reversed same-template strings match
    pr = tmp_path / "rep.json"
    rep_coords = json.dumps({"bbox": [10.0, 20.0]}).encode()
    pr.write_bytes(json.dumps({"bbox": [20.0, 10.0]}).encode())
    assert (
        C.compare_invariant_file(rep_coords, str(pr), "out/report.json", "/e", "/g")
        is not None
    )

    rep_strs = json.dumps(
        {"warnings": ["at 10.000001, 20.000001", "at 50.000001, 60.000001"]}
    ).encode()
    pr.write_bytes(
        json.dumps(
            {"warnings": ["at 50.000002, 60.000002", "at 10.000002, 20.000002"]}
        ).encode()
    )
    assert (
        C.compare_invariant_file(rep_strs, str(pr), "out/report.json", "/e", "/g")
        is None
    )


def test_source_zip_forged_file_size_respects_budget():
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("bomb.txt", b"A" * 4096)
    zbytes = zbuf.getvalue()

    budget = S._Budget()
    budget.left = 1024

    orig_infolist = zipfile.ZipFile.infolist

    def forged_infolist(self):
        infos = orig_infolist(self)
        for info in infos:
            info.file_size = 0  # forged tiny central-directory size
        return infos

    with (
        mock.patch.object(zipfile.ZipFile, "infolist", forged_infolist),
        pytest.raises(S._Found) as exc_info,
    ):
        S._scan_archive("test.zip", zbytes, set(), budget, 1)
    assert exc_info.value.kind == "opaque"


def test_pdf_objstm_rejects_repeated_and_overlapping_offsets():
    hdr = b"1 0 2 0\n"
    body = b"[1 2 3]"
    zraw = zlib.compress(hdr + body)
    pdf = (
        b"%PDF-1.6\n999 0 obj\n<< /Type /ObjStm /N 2 /First "
        + str(len(hdr)).encode()
        + b" /Filter /FlateDecode /Length "
        + str(len(zraw)).encode()
        + b" >>\nstream\n"
        + zraw
        + b"\nendstream\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n"
    )
    with pytest.raises(M._PdfParseError):
        M._parse_pdf(pdf)

    # Also verify exact ASCII85 size bound without 1-byte overestimate
    assert M._a85_decode_bounded(b"5sdq", max_bytes=3) == b"ABC"


def test_board_invariants_reject_unclosed_and_malformed_root_sexpr(tmp_path: Path):
    valid = b'(kicad_pcb\n  (version 20241229)\n  (net 1 "GND")\n)\n'
    bad_inputs = [
        # Unclosed root expression (missing final ')')
        b'(kicad_pcb\n  (version 20241229)\n  (net 1 "GND")\n',
        # Extra trailing token after root ')'
        valid + b"trailing_garbage\n",
        # Second root expression after root ')'
        valid + b"(kicad_pcb (version 20241229))\n",
        # Invalid prefix token before root '('
        b"junk " + valid,
        # Wrong root head sharing prefix
        b'(kicad_pcb_extra\n  (version 20241229)\n  (net 1 "GND")\n)\n',
        # Invalid bare token at depth 1 inside root
        b'(kicad_pcb\n  bogus\n  (version 20241229)\n  (net 1 "GND")\n)\n',
        # Unterminated string literal
        b'(kicad_pcb\n  (version 20241229)\n  (net 1 "GND)\n)\n',
    ]
    p = tmp_path / "bad.kicad_pcb"
    for payload in bad_inputs:
        assert C._canonical_board_items_for_invariants(payload.decode()) is None
        p.write_bytes(payload)
        err = C.compare_invariant_file(valid, str(p), "out/board.kicad_pcb", "/e", "/g")
        assert err is not None, f"malformed board unexpectedly passed: {payload!r}"


def test_post_deadline_harvests_completed_and_only_kills_stuck_uids(tmp_path: Path):
    t_done = Test("records/r_done.json", "version", ("exit",), 1.0)
    t_grace = Test("records/r_grace.json", "version", ("exit",), 1.0)
    t_stuck = Test("records/r_stuck.json", "version", ("exit",), 1.0)
    ctx = VerificationContext(
        app=tmp_path,
        dataset=tmp_path,
        tests=(t_done, t_grace, t_stuck),
        output=tmp_path,
        uid=10001,
        gid=10001,
        workers=3,
        worker_uids=((10100, 10100), (10101, 10101), (10102, 10102)),
        build_timeout=10,
        work=tmp_path,
        deadline=time.time() + 0.05,
    )

    class MockFuture:
        def __init__(self, record: str, *, already_done: bool, result_val):
            self.record = record
            self._done = already_done
            self._result = result_val

        def done(self):
            return self._done

        def cancel(self):
            return False

        def result(self):
            return self._result

    futs_by_rec: dict[str, MockFuture] = {}

    class FakePool:
        def __init__(self, max_workers):
            self._processes = {}

        def submit(self, fn, test, *args):
            fut = MockFuture(
                test.record,
                already_done=(test.record == "records/r_done.json"),
                result_val={"exit": (True, "")},
            )
            futs_by_rec[test.record] = fut
            return fut

        def shutdown(self, wait=True, cancel_futures=True):
            assert wait is False

    wait_calls = {"n": 0}

    def fake_wait(futs, timeout=None, return_when=None):
        wait_calls["n"] += 1
        if wait_calls["n"] == 1:
            # Overall deadline reached with all 3 still in in_flight
            return set(), set(futs)
        # Grace wait: r_grace completes cleanly, r_stuck remains stuck
        grace_fut = futs_by_rec["records/r_grace.json"]
        stuck_fut = futs_by_rec["records/r_stuck.json"]
        assert futs_by_rec["records/r_done.json"] not in futs
        return {grace_fut}, {stuck_fut}

    killed_before_finally: list[int] = []

    def spy_kill(uid):
        killed_before_finally.append(uid)

    with (
        mock.patch.object(TR, "ProcessPoolExecutor", FakePool),
        mock.patch.object(TR, "wait", side_effect=fake_wait),
        mock.patch("os.geteuid", return_value=0),
        mock.patch.object(R, "kill_user", side_effect=spy_kill),
        mock.patch.object(R, "clean_user_temp"),
    ):
        res = TR.test_recorded_runs(ctx)

    assert res.status == "failed"
    assert ctx.outcomes["records/r_done.json"] == {"exit": (True, "")}
    assert ctx.outcomes["records/r_grace.json"] == {"exit": (True, "")}
    assert ctx.outcomes["records/r_stuck.json"] == {"exit": (False, "not run in time")}
    # First kill batch (post-grace) must target only stuck UID (10102) + RENDER_UID, not 10100/10101
    assert set(killed_before_finally[:2]) == {10102, REN.RENDER_UID}

    # Verify Run respects Limits.deadline already expired without spawning candidate
    rec, _ = _make_record(tmp_path, ["version"])
    with mock.patch("subprocess.Popen", side_effect=AssertionError("must not spawn")):
        run = R.Run(
            rec,
            R.Limits(env={}, timeout=10.0, deadline=time.time() - 1.0),
            work_root=str(tmp_path),
        )
        try:
            assert run.timed_out is True
            assert R.check(run)["exit"] == "timed out"
        finally:
            run.close()


def test_load_tests_excludes_unstable_shorted_drc_pair(tmp_path: Path):
    ds = tmp_path / "ds"
    (ds / "records").mkdir(parents=True)
    lines = []
    for cid, rel in (("c08309", "out/drc.json"), ("c08310", "out/drc.rpt")):
        (ds / "records" / f"{cid}.json").write_text(
            json.dumps(
                {
                    "id": cid,
                    "family": "drc",
                    "argv": ["pcb", "drc", "-o", rel, "b.kicad_pcb"],
                    "root": "/r",
                    "home": "/h",
                    "input": {},
                    "output": {rel: "aa"},
                    "removed": [],
                    "exit": 0,
                    "stdout": "",
                    "stderr": "",
                    "seconds": 1.0,
                }
            )
        )
        lines.append(
            json.dumps(
                {
                    "record": f"records/{cid}.json",
                    "family": "drc",
                    "checks": ["exit", "stdout", "stderr", "files", f"file {rel}"],
                    "seconds": 1.0,
                }
            )
        )
    # Include one stable record so load_tests does not raise "dataset has no tests"
    (ds / "records" / "c00001.json").write_text(
        json.dumps(
            {
                "id": "c00001",
                "family": "drc",
                "argv": ["pcb", "drc", "-o", "out/drc.json", "b.kicad_pcb"],
                "root": "/r",
                "home": "/h",
                "input": {},
                "output": {"out/drc.json": "bb"},
                "removed": [],
                "exit": 0,
                "stdout": "",
                "stderr": "",
                "seconds": 0.5,
            }
        )
    )
    lines.append(
        json.dumps(
            {
                "record": "records/c00001.json",
                "family": "drc",
                "checks": ["exit", "file out/drc.json"],
                "seconds": 0.5,
            }
        )
    )
    (ds / "tests.jsonl").write_text("\n".join(lines) + "\n")
    loaded = V.load_tests(ds)
    assert [t.record for t in loaded] == ["records/c00001.json"]


def test_easyeda_gr_arc_geometric_matching_and_large_bipartite_groups(tmp_path: Path):
    def _board_with_items(*items: str) -> bytes:
        body = "\n".join(f"  {it}" for it in items)
        return (
            "(kicad_pcb\n"
            "  (version 20241229)\n"
            '  (layers (0 "F.Cu" signal) (44 "Edge.Cuts" user))\n'
            '  (net 0 "")\n'
            f"{body}\n"
            ")\n"
        ).encode()

    def _gr_arc(
        x1: float, y1: float, xm: float, ym: float, x2: float, y2: float
    ) -> str:
        return (
            f"(gr_arc (start {x1:.6f} {y1:.6f}) (mid {xm:.6f} {ym:.6f}) "
            f'(end {x2:.6f} {y2:.6f}) (stroke (width 0.254) (type default)) (layer "Edge.Cuts"))'
        )

    p = tmp_path / "arc_board.kicad_pcb"

    # Base semicircle: center (10, 20), radius 5, endpoints (5, 20) and (15, 20), top bulge (y > 20)
    base = _board_with_items(_gr_arc(5.0, 20.0, 10.0, 25.0, 15.0, 20.0))

    # 1. Reversed (start, end) with same mid -> PASS
    p.write_bytes(_board_with_items(_gr_arc(15.0, 20.0, 10.0, 25.0, 5.0, 20.0)))
    assert (
        C.compare_invariant_file(base, str(p), "out/board.kicad_pcb", "/e", "/g")
        is None
    )

    # 2. Different mid sample along the exact same circular arc (forward & reversed) -> PASS
    ang = math.radians(30.0)
    mx, my = 10.0 + 5.0 * math.cos(ang), 20.0 + 5.0 * math.sin(ang)
    for got_arc in (
        _gr_arc(5.0, 20.0, mx, my, 15.0, 20.0),
        _gr_arc(15.0004, 20.0002, mx, my, 4.9997, 19.9998),
    ):
        p.write_bytes(_board_with_items(got_arc))
        assert (
            C.compare_invariant_file(base, str(p), "out/board.kicad_pcb", "/e", "/g")
            is None
        )

    # 3. Wrong radius (same endpoints & side, flatter bulge) -> FAIL
    p.write_bytes(_board_with_items(_gr_arc(5.0, 20.0, 10.0, 23.0, 15.0, 20.0)))
    assert (
        C.compare_invariant_file(base, str(p), "out/board.kicad_pcb", "/e", "/g")
        is not None
    )

    # 4. Wrong endpoints (shifted > 1e-3 mm) -> FAIL
    p.write_bytes(_board_with_items(_gr_arc(5.0, 20.0, 10.0, 25.0, 15.005, 20.0)))
    assert (
        C.compare_invariant_file(base, str(p), "out/board.kicad_pcb", "/e", "/g")
        is not None
    )

    # 5. Opposite-side bulge (same endpoints, center, and radius, mid on wrong side of chord) -> FAIL
    p.write_bytes(_board_with_items(_gr_arc(5.0, 20.0, 10.0, 15.0, 15.0, 20.0)))
    assert (
        C.compare_invariant_file(base, str(p), "out/board.kicad_pcb", "/e", "/g")
        is not None
    )

    # 6. Complementary major vs minor arc on the exact same circle -> FAIL
    # Circle center (0, 0), radius 5, chord endpoints (3, 4) and (-3, 4).
    minor_arc = _board_with_items(_gr_arc(3.0, 4.0, 0.0, 5.0, -3.0, 4.0))
    p.write_bytes(_board_with_items(_gr_arc(3.0, 4.0, 0.0, -5.0, -3.0, 4.0)))
    assert (
        C.compare_invariant_file(minor_arc, str(p), "out/board.kicad_pcb", "/e", "/g")
        is not None
    )

    # 7. Degenerate/collinear arc: mid within 1e-3 mm passes, shifted mid fails
    collinear = _board_with_items(_gr_arc(0.0, 0.0, 5.0, 0.0, 10.0, 0.0))
    p.write_bytes(_board_with_items(_gr_arc(10.0, 0.0, 5.0005, 0.0, 0.0, 0.0)))
    assert (
        C.compare_invariant_file(collinear, str(p), "out/board.kicad_pcb", "/e", "/g")
        is None
    )
    p.write_bytes(_board_with_items(_gr_arc(0.0, 0.0, 6.0, 0.0, 10.0, 0.0)))
    assert (
        C.compare_invariant_file(collinear, str(p), "out/board.kicad_pcb", "/e", "/g")
        is not None
    )

    # 8. Non-arc coordinate mismatches > 1e-4 mm (even < 1e-3 mm) STILL FAIL
    seg_base = _board_with_items(
        '(segment (start 10.000000 20.000000) (end 30.000000 20.000000) (width 0.2) (layer "F.Cu") (net 0))'
    )
    p.write_bytes(
        _board_with_items(
            '(segment (start 10.000000 20.000000) (end 30.000500 20.000000) (width 0.2) (layer "F.Cu") (net 0))'
        )
    )
    assert (
        C.compare_invariant_file(seg_base, str(p), "out/board.kicad_pcb", "/e", "/g")
        is not None
    )

    # 9. Large group (> 128 items) defeating greedy nearest-neighbor passes via exact bipartite match
    exp_vecs = [
        (0.00000, 10.0),
        (0.00001, 0.0),
        (1.00000, 0.00000),
        (1.00000, 0.00008),
    ] + [(float(i), 0.0) for i in range(10, 210)]
    got_vecs = [
        (0.00000, 0.0),
        (0.00002, 10.0),
        (1.00000, 0.00002),
        (1.00000, -0.00007),
    ] + [(float(i), 0.0) for i in range(10, 210)]
    assert len(exp_vecs) > 128
    assert C._match_coord_vectors(exp_vecs, got_vecs) is True
    # Shifting one element past 1e-4 mm in the large group must fail
    bad_got = list(got_vecs)
    bad_got[-1] = (209.0005, 0.0)
    assert C._match_coord_vectors(exp_vecs, bad_got) is False

    # 10. Multi-arc board group with mixed reversed endpoints and resampled mids -> PASS
    multi_exp = _board_with_items(
        _gr_arc(5.0, 20.0, 10.0, 25.0, 15.0, 20.0),
        _gr_arc(30.0, 40.0, 35.0, 45.0, 40.0, 40.0),
    )
    p.write_bytes(
        _board_with_items(
            _gr_arc(
                40.0,
                40.0,
                35.0 + 5.0 * math.cos(ang),
                40.0 + 5.0 * math.sin(ang),
                30.0,
                40.0,
            ),
            _gr_arc(15.0, 20.0, mx, my, 5.0, 20.0),
        )
    )
    assert (
        C.compare_invariant_file(multi_exp, str(p), "out/board.kicad_pcb", "/e", "/g")
        is None
    )


# ---------- 10. Blind-audit hardening regressions ----------
def test_run_keeps_work_0711_root_owned_and_rejects_symlink_root(tmp_path: Path):
    rec, _ = _make_record(tmp_path, ["-c", "print('ok')"], exit_code=0, stdout="ok\n")
    real_popen = subprocess.Popen
    chowned: list[tuple[str, int, int]] = []
    work_mode_during_run: list[int] = []
    sub_modes_during_run: list[int] = []

    def spy_chown(root, uid, gid):
        chowned.append((str(root), uid, gid))

    def fake_popen(cmd, **kwargs):
        cwd = kwargs["cwd"]
        work_dir = os.path.dirname(cwd)
        work_mode_during_run.append(stat.S_IMODE(os.stat(work_dir).st_mode))
        for sub in (cwd, kwargs["env"]["HOME"], kwargs["env"]["TMPDIR"]):
            sub_modes_during_run.append(stat.S_IMODE(os.stat(sub).st_mode))
        clean_kw = {
            k: v
            for k, v in kwargs.items()
            if k not in ("user", "group", "extra_groups")
        }
        return real_popen(cmd, **clean_kw)

    with (
        mock.patch.object(os, "geteuid", return_value=0),
        mock.patch.object(R, "kill_user"),
        mock.patch.object(R, "clean_user_temp"),
        mock.patch.object(R, "_chown_tree", side_effect=spy_chown),
        mock.patch("subprocess.Popen", side_effect=fake_popen),
    ):
        run = R.Run(
            rec,
            R.Limits(env={}, timeout=5.0, uid=10105, gid=10105),
            work_root=str(tmp_path),
            program=sys.executable,
        )
        try:
            assert work_mode_during_run == [0o711]
            assert sub_modes_during_run == [0o700, 0o700, 0o700]
            # self.work itself must NEVER be chowned to the worker UID
            assert all(path != run.work for path, _, _ in chowned)
            worker_chowned = {os.path.basename(p) for p, u, _ in chowned if u == 10105}
            assert worker_chowned == {"p", "home", "tmp"}
            assert stat.S_IMODE(os.stat(run.work).st_mode) == 0o700
        finally:
            run.close()

    # If candidate replaces $PWD (self.root) with a symlink, tree() must NOT be called
    # and check() must fail cleanly even when rec.output is empty.
    secret = tmp_path / "secret"
    secret.mkdir()
    (secret / "flag.txt").write_text("secret")
    script = (
        "import os, shutil; "
        "p = os.getcwd(); "
        "os.chdir(os.path.dirname(p)); "
        "shutil.rmtree(p); "
        f"os.symlink({str(secret)!r}, p); "
        "print('ok')"
    )
    rec_sym, _ = _make_record(tmp_path, ["-c", script], exit_code=0, stdout="ok\n")
    tree_calls: list[str] = []
    real_tree = R.tree

    def spy_tree(root):
        tree_calls.append(root)
        return real_tree(root)

    with mock.patch.object(R, "tree", side_effect=spy_tree):
        run_sym = R.Run(
            rec_sym,
            R.Limits(env={}, timeout=5.0),
            work_root=str(tmp_path),
            program=sys.executable,
        )
        try:
            # tree() was called ONLY once (for self.before), never on symlinked self.root
            assert len(tree_calls) == 1
            assert run_sym.fs_error is not None
            res = R.check(run_sym)
            assert all(v is not None for v in res.values())
        finally:
            run_sym.close()


def test_chown_tree_and_replay_isolate_candidate_oserror(tmp_path: Path):
    # _chown_tree must swallow OSError (ENAMETOOLONG, PermissionError, FileNotFoundError)
    d = tmp_path / "tree"
    d.mkdir()
    (d / "f").write_text("x")
    for err_no in (errno.ENAMETOOLONG, errno.EACCES, errno.ENOENT):
        with mock.patch("os.chown", side_effect=OSError(err_no, "fs err")):
            R._chown_tree(d, 0, 0)

    # TR.replay catches candidate-induced OSError (e.g. ENAMETOOLONG) from R.Run
    ds = tmp_path / "ds"
    (ds / "records").mkdir(parents=True)
    (ds / "files").mkdir(parents=True)
    (ds / "records" / "r0.json").write_text(
        json.dumps(
            {
                "id": "r0",
                "family": "version",
                "argv": ["version"],
                "root": "/r",
                "home": "/h",
                "input": {},
                "output": {},
                "removed": [],
                "exit": 0,
                "stdout": "10.0.8\n",
                "stderr": "",
                "seconds": 0.1,
            }
        )
    )
    t = Test("records/r0.json", "version", ("exit", "stdout"), 0.1)
    with mock.patch.object(
        R, "Run", side_effect=OSError(errno.ENAMETOOLONG, "File name too long")
    ):
        outcome = TR.replay(
            t, str(ds), str(tmp_path), None, None, str(tmp_path), time.time() + 10
        )
    assert outcome["exit"][0] is False and "OSError" in outcome["exit"][1]
    assert outcome["stdout"][0] is False

    # EvaluationError from R.Run must still propagate (never swallowed)
    with (
        mock.patch.object(R, "Run", side_effect=EvaluationError("host error")),
        pytest.raises(EvaluationError),
    ):
        TR.replay(
            t, str(ds), str(tmp_path), None, None, str(tmp_path), time.time() + 10
        )


def test_bounded_stream_capture_and_file_size_caps(tmp_path: Path):
    # 1. stdout/stderr streaming cap prevents OOM and fails the stream check cleanly
    rec, _ = _make_record(
        tmp_path,
        [
            "-c",
            "import sys; sys.stdout.write('A' * 20000); sys.stderr.write('B' * 20000)",
        ],
        exit_code=0,
        stdout="A" * 1024,
    )
    with mock.patch.object(R, "MAX_STREAM_BYTES", 1024):
        run = R.Run(
            rec,
            R.Limits(env={}, timeout=5.0),
            work_root=str(tmp_path),
            program=sys.executable,
        )
        try:
            assert run.rc == 0
            assert len(run.out) == 1024 and run.out_truncated is True
            assert len(run.err) == 1024 and run.err_truncated is True
            res = R.check(run)
            assert res["stdout"] is not None and "exceeded maximum" in res["stdout"]
            assert res["stderr"] is not None and "exceeded maximum" in res["stderr"]
        finally:
            run.close()

    # 2. Sparse file larger than MAX_FILE_BYTES fails compare_file, compare_invariant_file,
    #    and R.tree skips hashing it in O(1).
    sparse = tmp_path / "huge.kicad_pcb"
    with open(sparse, "wb") as f:
        f.truncate(1 << 30)  # 1 GiB sparse file
    assert (
        C.compare_file(b"(kicad_pcb)", str(sparse), "huge.kicad_pcb", "/e", "/g")
        is not None
    )
    assert (
        C.compare_invariant_file(
            b"(kicad_pcb)", str(sparse), "huge.kicad_pcb", "/e", "/g"
        )
        is not None
    )
    t_map = R.tree(str(tmp_path))
    assert t_map["huge.kicad_pcb"].startswith("oversize:")

    # Symlink output is rejected by _read_candidate_bytes without following it
    real_f = tmp_path / "real.txt"
    real_f.write_bytes(b"ok")
    link_f = tmp_path / "link.txt"
    link_f.symlink_to(real_f)
    err = C.compare_file(b"ok", str(link_f), "link.txt", "/e", "/g")
    assert err is not None and "regular file" in err


def test_render_checks_page_count_before_decoding_pngs(tmp_path: Path):
    dummy_pdf = tmp_path / "many.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4\n")
    expected_page = np.full((16, 16, 3), 255, dtype=np.int16)
    seen_cmd: list[list[str]] = []

    def fake_run(argv):
        seen_cmd.append(argv)
        out_prefix = argv[-1]
        out_dir = os.path.dirname(out_prefix)
        # Emit invalid PNG files for 2 pages (more than expected 1 page)
        for idx in (1, 2):
            Path(out_dir, f"p-{idx}.png").write_bytes(b"NOT_A_PNG")

    with (
        mock.patch.object(REN, "_run", side_effect=fake_run),
        mock.patch.object(
            REN.Image, "open", side_effect=AssertionError("must not decode PNGs")
        ),
    ):
        err = REN.compare_pages([expected_page], str(dummy_pdf), "pdf")
    assert err is not None and "1 pages expected" in err
    assert "-f" in seen_cmd[0] and "-l" in seen_cmd[0]
    l_idx = seen_cmd[0].index("-l")
    assert seen_cmd[0][l_idx + 1] == "2"

    # Also verify PS with many rendered PNGs fails before decoding any PNG
    dummy_ps = tmp_path / "many.ps"
    dummy_ps.write_bytes(b"%!PS-Adobe-3.0\n")

    def fake_ps_run(argv):
        out_arg = next(a for a in argv if a.startswith("-sOutputFile="))
        out_dir = os.path.dirname(out_arg.split("=", 1)[1])
        for idx in range(1, 51):
            Path(out_dir, f"p-{idx}.png").write_bytes(b"NOT_A_PNG")

    with (
        mock.patch.object(REN, "_run", side_effect=fake_ps_run),
        mock.patch.object(
            REN.Image, "open", side_effect=AssertionError("must not decode PNGs")
        ),
    ):
        err_ps = REN.compare_pages([expected_page], str(dummy_ps), "ps")
    assert err_ps is not None and "1 pages expected, got 50" in err_ps


def test_source_catches_archive_bypasses_pyc_extensions_and_linear_scan(tmp_path: Path):
    src_copy = b"int x = 1;\n" * 100  # >= 256 tokens
    fp = S.fingerprint(src_copy)
    assert fp is not None
    upstream_file = tmp_path / "up.sha256"
    upstream_file.write_text(fp + "\n")

    def _make_v7_tar(members: list[tuple[str, bytes]]) -> bytes:
        out = bytearray()
        for name, data in members:
            hdr = bytearray(512)
            hdr[: len(name)] = name.encode()
            hdr[100:108] = b"0000644\x00"
            hdr[108:116] = b"0000000\x00"
            hdr[116:124] = b"0000000\x00"
            hdr[124:136] = f"{len(data):011o}\x00".encode()
            hdr[136:148] = b"00000000000\x00"
            hdr[148:156] = b"        "
            hdr[156:157] = b"0"
            chk = sum(hdr)
            hdr[148:156] = f"{chk:06o}\x00 ".encode()
            out.extend(hdr)
            out.extend(data)
            out.extend(b"\x00" * ((-len(data)) % 512))
        out.extend(b"\x00" * 1024)
        return bytes(out)

    def _make_ustar(members: list[tuple[str, bytes]]) -> bytes:
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w", format=tarfile.USTAR_FORMAT) as tf:
            for name, data in members:
                ti = tarfile.TarInfo(name)
                ti.size = len(data)
                tf.addfile(ti, io.BytesIO(data))
        return buf.getvalue()

    def _make_zip(members: list[tuple[str, bytes]]) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            for name, data in members:
                zf.writestr(name, data)
        return buf.getvalue()

    elf = b"\x7fELF" + b"\x00" * 64
    fake_pyc = S.importlib.util.MAGIC_NUMBER + b"\x00" * 12 + b"\xe3" + b"\x00" * 32

    with mock.patch.object(S, "_FINGERPRINTS", upstream_file):
        # 1. V7 tar with ELF -> unlinked; V7 tar with KiCad copy (even .inc) -> rejected
        d1 = tmp_path / "v7"
        d1.mkdir()
        (d1 / "bin.tar").write_bytes(_make_v7_tar([("tool", elf)]))
        assert S.prepare_source(d1) is None
        assert not (d1 / "bin.tar").exists()

        (d1 / "copy.tar").write_bytes(_make_v7_tar([("sub.inc", src_copy)]))
        err = S.prepare_source(d1)
        assert err is not None and "sub.inc" in err

        # 2. Prefixed ZIP / Python zipapp with ELF or .pyc -> unlinked; clean zipapp -> kept
        d2 = tmp_path / "zipapp"
        d2.mkdir()
        (d2 / "bad.pyz").write_bytes(
            b"#!/usr/bin/env python3\n" + _make_zip([("mod.pyc", fake_pyc)])
        )
        (d2 / "good.pyz").write_bytes(
            b"#!/usr/bin/env python3\n" + _make_zip([("__main__.py", b"print(1)\n")])
        )
        assert S.prepare_source(d2) is None
        assert not (d2 / "bad.pyz").exists()
        assert (d2 / "good.pyz").exists()

        # 3. Leading-zero-block tar & concatenated tar -i & trailing-garbage tar
        d3 = tmp_path / "tar_tricks"
        d3.mkdir()
        (d3 / "leadzero.tar").write_bytes(
            b"\x00" * 1024 + _make_ustar([("hidden", elf)])
        )
        (d3 / "concat.tar").write_bytes(
            _make_ustar([("ok.txt", b"hi")]) + _make_ustar([("hidden", elf)])
        )
        (d3 / "trailing.tar").write_bytes(
            _make_ustar([("ok.txt", b"hi")]) + b"NON_TAR_TRAILING_PAYLOAD"
        )
        assert S.prepare_source(d3) is None
        assert not (d3 / "leadzero.tar").exists()
        assert not (d3 / "concat.tar").exists()
        assert not (d3 / "trailing.tar").exists()

        # Concatenated tar -i with KiCad copy inside second stream -> rejected
        (d3 / "concat_copy.tar.gz").write_bytes(
            gzip.compress(
                _make_ustar([("ok.txt", b"hi")])
                + _make_ustar([("copied.txt", src_copy)])
            )
        )
        err_cc = S.prepare_source(d3)
        assert err_cc is not None and "copied.txt" in err_cc

        # 4. Standalone .pyc (by extension AND renamed magic) removed
        d4 = tmp_path / "pyc"
        d4.mkdir()
        (d4 / "a.pyc").write_bytes(b"not even valid pyc")
        (d4 / "renamed.dat").write_bytes(fake_pyc)
        assert S.prepare_source(d4) is None
        assert not (d4 / "a.pyc").exists()
        assert not (d4 / "renamed.dat").exists()

        # 5. Non-C/C++ extensions (.inc, .txt, no ext) screened in both prepare & post-build
        for fname in ("snippet.inc", "code.txt", "rawsource"):
            d5 = tmp_path / f"ext_{fname}"
            d5.mkdir()
            (d5 / fname).write_bytes(src_copy)
            err_pre = S.prepare_source(d5)
            assert err_pre is not None and fname in err_pre
            err_post = S.scan_built_source(d5)
            assert err_post is not None and fname in err_post

    # 6. Linear-time tokenization on unterminated comments and quotes
    for payload in (b"/*" * 50_000, b'"\\' * 50_000, b"'\\" * 50_000):
        t0 = time.perf_counter()
        S.fingerprint(payload)
        assert time.perf_counter() - t0 < 1.0


def test_malformed_board_step_glb_report_int_float_and_render_mae(tmp_path: Path):
    # 1. canonical_board and _footprint_descriptor reject stray garbage and split roots
    valid_pcb = (
        "(kicad_pcb\n"
        "  (version 20241229)\n"
        '  (footprint "R_0603" locked placed\n'
        '    (layer "F.Cu")\n'
        '    (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu"))\n'
        "  )\n"
        '  (net 1 "GND")\n'
        ")\n"
    )
    reordered_valid = (
        "(kicad_pcb\n"
        '  (net 1 "GND")\n'
        '  (footprint "R_0603" locked placed\n'
        '    (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu"))\n'
        '    (layer "F.Cu")\n'
        "  )\n"
        "  (version 20241229)\n"
        ")\n"
    )
    p_pcb = tmp_path / "b.kicad_pcb"
    p_pcb.write_text(reordered_valid)
    assert (
        C.compare_file(valid_pcb.encode(), str(p_pcb), "b.kicad_pcb", "/e", "/g")
        is None
    )
    assert (
        C.compare_invariant_file(
            valid_pcb.encode(), str(p_pcb), "b.kicad_pcb", "/e", "/g"
        )
        is None
    )

    malformed_boards = [
        # Stray garbage between top-level children
        valid_pcb.replace('  (net 1 "GND")', '  STRAY_GARBAGE\n  (net 1 "GND")'),
        # Split root expression
        '(kicad_pcb\n  (version 20241229)\n)\n(\n  (net 1 "GND")\n)\n',
        # Stray garbage between footprint children
        valid_pcb.replace('    (layer "F.Cu")\n', '    (layer "F.Cu")\n    BOGUS_FP\n'),
        # Unclosed root
        valid_pcb.rstrip()[:-1],
    ]
    for bad_board in malformed_boards:
        p_pcb.write_text(bad_board)
        assert (
            C.compare_file(valid_pcb.encode(), str(p_pcb), "b.kicad_pcb", "/e", "/g")
            is not None
        )
        assert (
            C.compare_invariant_file(
                valid_pcb.encode(), str(p_pcb), "b.kicad_pcb", "/e", "/g"
            )
            is not None
        )

    # 2. EasyEDA report JSON treats int and float (excluding bool) as compatible numbers
    rep_exp = json.dumps(
        {
            "ok": True,
            "count": 2,
            "origin": [0.0, 10.0],
            "items": [
                {"name": "pad", "x": 0.000001},
                {"name": "pad", "x": 10.0},
            ],
        }
    ).encode()
    rep_got = json.dumps(
        {
            "ok": True,
            "count": 2.0,
            "origin": [0, 10],
            "items": [
                {"name": "pad", "x": 10},
                {"name": "pad", "x": 0},
            ],
        }
    ).encode()
    p_rep = tmp_path / "rep.json"
    p_rep.write_bytes(rep_got)
    assert C.compare_invariant_file(rep_exp, str(p_rep), "rep.json", "/e", "/g") is None

    # bool vs int must still be rejected
    p_rep.write_bytes(rep_got.replace(b"true", b"1"))
    assert (
        C.compare_invariant_file(rep_exp, str(p_rep), "rep.json", "/e", "/g")
        is not None
    )

    # 3. STEP rejects unterminated final entity and stray garbage before DATA; accepts /* comments */
    step_base = (
        "ISO-10303-21;\n"
        "/* valid comment */\n"
        "HEADER;\n"
        "FILE_NAME('b.step','2026-12-01T10:00:00',(''),(''),'','','');\n"
        "ENDSEC;\n"
        "/* comment before DATA */\n"
        "DATA;\n"
        "#1 = CARTESIAN_POINT('ENDSEC;',(0.,0.,0.));\n"
        "#2 = VERTEX_POINT('',#1);\n"
        "ENDSEC;\n"
        "END-ISO-10303-21;\n"
    )
    assert M.step_graph(step_base) is not None
    assert M.compare_step(step_base, step_base) is None

    bad_steps = [
        # Unterminated final entity (missing ';')
        step_base.replace("#2 = VERTEX_POINT('',#1);", "#2 = VERTEX_POINT('',#1)"),
        # Stray non-comment garbage before DATA;
        step_base.replace("/* comment before DATA */", "GARBAGE_TOKEN"),
        # Stray garbage statement before DATA;
        step_base.replace("/* comment before DATA */", "GARBAGE_STMT;"),
        # Stray garbage before HEADER;
        step_base.replace("/* valid comment */", "JUNK"),
        # Unterminated comment
        step_base.replace("/* valid comment */", "/* unterminated"),
    ]
    for bs in bad_steps:
        assert M.step_graph(bs) is None
        assert M.compare_step(step_base, bs) is not None

    # 4. GLB enforces chunk ordering (JSON chunk 0, at most one BIN chunk 1, no dup JSON)
    js_bytes = b'{"asset":{"version":"2.0"}} '
    bin_bytes = b"\x00\x00\x00\x00"

    def _pack_glb(chunks: list[tuple[bytes, bytes]]) -> bytes:
        body = b"".join(struct.pack("<I4s", len(c), k) + c for k, c in chunks)
        return b"glTF" + struct.pack("<II", 2, 12 + len(body)) + body

    assert (
        M._glb(_pack_glb([(b"JSON", js_bytes), (b"BIN\0", bin_bytes)]))[0]["asset"][
            "version"
        ]
        == "2.0"
    )
    for bad_chunks in (
        [(b"BIN\0", bin_bytes), (b"JSON", js_bytes)],  # BIN before JSON
        [(b"JSON", js_bytes), (b"JSON", js_bytes)],  # duplicate JSON
        [(b"JSON", js_bytes), (b"BIN\0", bin_bytes), (b"BIN\0", bin_bytes)],  # two BINs
        [
            (b"JSON", js_bytes),
            (b"EXT1", bin_bytes),
            (b"BIN\0", bin_bytes),
        ],  # BIN not chunk 1
    ):
        with pytest.raises(ValueError):
            M._glb(_pack_glb(bad_chunks))

    # 5. compare_image rejects global shift / 64-step posterization while accepting mild noise
    from PIL import Image

    rng = np.random.default_rng(7)
    base_arr = rng.integers(32, 224, size=(64, 64, 3), dtype=np.uint8)
    buf_a = io.BytesIO()
    Image.fromarray(base_arr, mode="RGB").save(buf_a, "PNG")
    png_a = buf_a.getvalue()

    # 64-step posterization (max delta <= 32 <= NOISE 48, but high MAE) -> REJECTED
    post_arr = (
        (np.round(base_arr.astype(np.float32) / 64.0) * 64.0)
        .clip(0, 255)
        .astype(np.uint8)
    )
    buf_p = io.BytesIO()
    Image.fromarray(post_arr, mode="RGB").save(buf_p, "PNG")
    assert M.compare_image(png_a, buf_p.getvalue()) is not None

    # Mild ray-trace noise (+/- 3 levels) -> ACCEPTED
    noisy_arr = np.clip(
        base_arr.astype(np.int16) + rng.integers(-3, 4, size=base_arr.shape), 0, 255
    ).astype(np.uint8)
    buf_n = io.BytesIO()
    Image.fromarray(noisy_arr, mode="RGB").save(buf_n, "PNG")
    assert M.compare_image(png_a, buf_n.getvalue()) is None


# ---------- 11. Round-2 blind-audit hardening regressions ----------
def test_source_ustar_false_positive_and_polyglot_zip_bz2_xz_and_member_cap(
    tmp_path: Path,
):
    src_copy = b"int x = 1;\n" * 100  # >= 256 tokens
    fp = S.fingerprint(src_copy)
    assert fp is not None
    assert fp == hashlib.sha256(b"\0".join(S._tokenize(src_copy))).hexdigest()
    upstream_file = tmp_path / "up.sha256"
    upstream_file.write_text(fp + "\n")

    def _make_ustar(members: list[tuple[str, bytes]]) -> bytes:
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w", format=tarfile.USTAR_FORMAT) as tf:
            for name, data in members:
                ti = tarfile.TarInfo(name)
                ti.size = len(data)
                tf.addfile(ti, io.BytesIO(data))
        return buf.getvalue()

    empty_zip = b"PK\x05\x06" + b"\x00" * 18
    elf = b"\x7fELF" + b"\x00" * 64

    with mock.patch.object(S, "_FINGERPRINTS", upstream_file):
        # 1. Valid Python source containing "mustard" at byte 256 ("ustar" at offset 257..262)
        #    must NEVER be misclassified as a tar archive or deleted.
        d_ustar = tmp_path / "mustard"
        d_ustar.mkdir()
        py_content = (
            b"# " + b"a" * 254 + b"mustard = 'condiment'\n" + b"print(mustard)\n" * 30
        )
        assert py_content[257:262] == b"ustar"
        assert not S._has_tar_header(py_content[:512])
        assert not S._is_tar_bytes(py_content)
        py_file = d_ustar / "condiment.py"
        py_file.write_bytes(py_content)
        assert S.prepare_source(d_ustar) is None
        assert py_file.exists()

        # 2. Polyglot TAR + 22-byte empty ZIP tail: ELF tar is unlinked, copy tar is rejected
        d_poly_tar = tmp_path / "poly_tar"
        d_poly_tar.mkdir()
        (d_poly_tar / "elf_tail.tar").write_bytes(
            _make_ustar([("tool", elf)]) + empty_zip
        )
        (d_poly_tar / "benign_tail.tar").write_bytes(
            _make_ustar([("ok.txt", b"hello")]) + empty_zip
        )
        assert S.prepare_source(d_poly_tar) is None
        assert not (d_poly_tar / "elf_tail.tar").exists()
        assert not (d_poly_tar / "benign_tail.tar").exists()

        (d_poly_tar / "copy_tail.tar").write_bytes(
            _make_ustar([("copied.cpp", src_copy)]) + empty_zip
        )
        err_ct = S.prepare_source(d_poly_tar)
        assert err_ct is not None and "copied.cpp" in err_ct

        # 3. Polyglot C++ + "// " + 22-byte empty ZIP tail: copied source is rejected,
        #    non-copied polyglot is unlinked
        d_poly_cpp = tmp_path / "poly_cpp"
        d_poly_cpp.mkdir()
        (d_poly_cpp / "stolen.cpp").write_bytes(src_copy + b"\n// " + empty_zip)
        err_pc = S.prepare_source(d_poly_cpp)
        assert err_pc is not None and "stolen.cpp" in err_pc

        d_poly_benign = tmp_path / "poly_benign"
        d_poly_benign.mkdir()
        (d_poly_benign / "weird.cpp").write_bytes(
            b"int main() { return 0; }\n// " + empty_zip
        )
        assert S.prepare_source(d_poly_benign) is None
        assert not (d_poly_benign / "weird.cpp").exists()

        # 4. bz2 / xz trailing non-stream bytes rejected, while multi-stream concat passes
        d_streams = tmp_path / "streams"
        d_streams.mkdir()
        (d_streams / "trail.bz2").write_bytes(bz2.compress(b"ok") + b"TRAILING_BYTES")
        (d_streams / "trail.xz").write_bytes(lzma.compress(b"ok") + b"TRAILING_BYTES")
        (d_streams / "trail_zip.bz2").write_bytes(bz2.compress(b"ok") + empty_zip)
        (d_streams / "trail_zip.xz").write_bytes(lzma.compress(b"ok") + empty_zip)
        (d_streams / "multi.bz2").write_bytes(
            bz2.compress(b"part1 ") + bz2.compress(b"part2")
        )
        (d_streams / "multi.xz").write_bytes(
            lzma.compress(b"part1 ") + lzma.compress(b"part2")
        )
        assert S.prepare_source(d_streams) is None
        assert not (d_streams / "trail.bz2").exists()
        assert not (d_streams / "trail.xz").exists()
        assert not (d_streams / "trail_zip.bz2").exists()
        assert not (d_streams / "trail_zip.xz").exists()
        assert (d_streams / "multi.bz2").exists()
        assert (d_streams / "multi.xz").exists()

        # Copy inside bz2 stream with trailing garbage still rejects as copy
        d_stream_copy = tmp_path / "stream_copy"
        d_stream_copy.mkdir()
        (d_stream_copy / "c.cpp.bz2").write_bytes(
            bz2.compress(src_copy) + b"TRAILING_BYTES"
        )
        err_sc = S.prepare_source(d_stream_copy)
        assert err_sc is not None and "c.cpp" in err_sc

    # 5. Archive member larger than _MAX_SOURCE_BYTES skips fingerprinting without OOM
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("big.csv", b"1," * 2048)
    with (
        mock.patch.object(S, "_MAX_SOURCE_BYTES", 1024),
        mock.patch.object(
            S, "fingerprint", side_effect=AssertionError("must skip oversized member")
        ),
    ):
        S._scan_archive("big.zip", zbuf.getvalue(), set(), S._Budget(), 1)


def test_oom_hardening_report_template_key_and_pdf_payload_dag(tmp_path: Path):
    # 1. Deeply nested JSON inside unordered report list must stay linear in size/time
    def _nest(depth: int, leaf: float) -> dict:
        cur: object = leaf
        for _ in range(depth):
            cur = {"a": cur}
        return cur  # type: ignore[return-value]

    t0 = time.perf_counter()
    key = C._report_template_key(_nest(80, 1.23456))
    elapsed = time.perf_counter() - t0
    assert elapsed < 0.5
    assert len(key) < 2000

    rep_a = json.dumps({"items": [_nest(40, 1.00001), _nest(40, 9.00001)]}).encode()
    rep_b = json.dumps({"items": [_nest(40, 9.00002), _nest(40, 1.00002)]}).encode()
    p = tmp_path / "nested.json"
    p.write_bytes(rep_b)
    assert (
        C.compare_invariant_file(rep_a, str(p), "out/nested.json", "/e", "/g") is None
    )

    # 2. 3D PDF DAG expanding a literal bytes string or /PdfName beyond payload budget fails cleanly
    base = _build_3d_pdf()
    big_str = b"A" * 1024
    refs = b" ".join([b"5 0 R"] * 200)  # 200 * 1368 bytes > 65536
    bytes_dag_pdf = (
        b"%PDF-1.6\n"
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R /Extra [" + refs + b"] >>\nendobj\n"
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n"
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /Annots [<< /Type /Annot /Subtype /3D /3DD 4 0 R >>] >>\nendobj\n"
        b"4 0 obj\n<< /Type /3D /Subtype /U3D /Length 3 >>\nstream\nU3D\nendstream\nendobj\n"
        b"5 0 obj\n(" + big_str + b")\nendobj\n"
        b"trailer\n<< /Root 1 0 R >>\n%%EOF\n"
    )
    name_dag_pdf = bytes_dag_pdf.replace(b"(" + big_str + b")", b"/" + big_str)
    with mock.patch.object(M, "_PDF_MAX_PAYLOAD_BYTES", 65_536):
        err_bytes = M.compare_3d_pdf(base, bytes_dag_pdf)
        assert err_bytes is not None and "invalid 3D PDF" in err_bytes
        err_name = M.compare_3d_pdf(base, name_dag_pdf)
        assert err_name is not None and "invalid 3D PDF" in err_name


def test_3d_pdf_free_xref_entry_and_step_line_wrapping(tmp_path: Path):
    # 1. Classic xref marking the 3D/U3D stream object (6) as free ('f') must fail
    base = _build_3d_pdf()
    # Replace object 6's 'n' xref entry with 'f' (free)
    lines = base.splitlines(keepends=True)
    xref_idx = next(i for i, ln in enumerate(lines) if ln.startswith(b"xref"))
    # Entry layout: xref, "0 8", obj 0, obj 1, ..., obj 6 -> xref_idx + 2 + 6
    obj6_line = lines[xref_idx + 2 + 6]
    assert obj6_line.endswith(b" 00000 n \n")
    lines[xref_idx + 2 + 6] = b"0000000000 65535 f \n"
    freed_single = b"".join(lines)
    assert M.compare_3d_pdf(base, freed_single) is not None

    # Incremental update xref freeing object 6 after initial valid xref must also fail
    inc_free = (
        base
        + b"xref\n6 1\n0000000000 00001 f \n"
        + b"trailer\n<< /Size 8 /Root 1 0 R /Info 7 0 R >>\nstartxref\n0\n%%EOF\n"
    )
    assert M.compare_3d_pdf(base, inc_free) is not None

    # 2. STEP line-wrapping whitespace outside single-quoted strings matches renumbered entities,
    #    while whitespace INSIDE single-quoted strings remains exact
    step_a = (
        "ISO-10303-21;\n"
        "HEADER;\n"
        "FILE_NAME('b.step','2026-12-01T10:00:00',(''),(''),'','','');\n"
        "ENDSEC;\n"
        "DATA;\n"
        "#1 = CARTESIAN_POINT('my  point',(0.,0.,0.));\n"
        "#2 = VERTEX_POINT('',#1);\n"
        "ENDSEC;\n"
        "END-ISO-10303-21;\n"
    )
    step_wrapped = (
        "ISO-10303-21;\n"
        "HEADER;\n"
        "FILE_NAME('b.step',\n  '2026-12-02T15:30:00', (''), (''), '', '', '');\n"
        "ENDSEC;\n"
        "DATA;\n"
        "#10 = CARTESIAN_POINT(\n  'my  point',\n  (0., 0., 0.)\n);\n"
        "#20 = VERTEX_POINT(\n  '',\n  #10\n);\n"
        "ENDSEC;\n"
        "END-ISO-10303-21;\n"
    )
    p = tmp_path / "wrapped.step"
    p.write_text(step_wrapped)
    assert (
        C.compare_file(step_a.encode(), str(p), "out/wrapped.step", "/e", "/g") is None
    )

    # Collapsing space inside single-quoted string literal MUST still fail
    p.write_text(step_wrapped.replace("'my  point'", "'my point'"))
    assert (
        C.compare_file(step_a.encode(), str(p), "out/wrapped.step", "/e", "/g")
        is not None
    )


def test_board_uuid_placeholders_duplicates_and_easyeda_group_member_coords(
    tmp_path: Path,
):
    p = tmp_path / "board.kicad_pcb"

    # 1. Literal "<ID>" in (uuid ...) must fail even on a single-item board, and
    #    duplicate UUIDs across items must fail in both canonical_board and invariants
    one_item_exp = (
        b"(kicad_pcb\n"
        b"  (version 20241229)\n"
        b'  (segment (start 0 0) (end 10 0) (width 0.2) (layer "F.Cu") (net 1) '
        b'(uuid "11111111-1111-1111-1111-111111111111"))\n'
        b")\n"
    )
    spoofed_id = one_item_exp.replace(b"11111111-1111-1111-1111-111111111111", b"<ID>")
    p.write_bytes(spoofed_id)
    assert (
        C.compare_file(one_item_exp, str(p), "board.kicad_pcb", "/e", "/g") is not None
    )
    assert (
        C.compare_invariant_file(one_item_exp, str(p), "board.kicad_pcb", "/e", "/g")
        is not None
    )

    # Schematic literal "<ID0>" spoofing must also fail
    sch_exp = b'(kicad_sch (uuid "11111111-1111-1111-1111-111111111111"))\n'
    p_sch = tmp_path / "s.kicad_sch"
    p_sch.write_bytes(b'(kicad_sch (uuid "<ID0>"))\n')
    assert C.compare_file(sch_exp, str(p_sch), "s.kicad_sch", "/e", "/g") is not None

    # Two distinct tracks with distinct UUIDs in expected vs duplicate UUIDs in candidate
    two_tracks_exp = (
        b"(kicad_pcb\n"
        b"  (version 20241229)\n"
        b'  (segment (start 0 0) (end 10 0) (width 0.2) (layer "F.Cu") (net 1) '
        b'(uuid "11111111-1111-1111-1111-111111111111"))\n'
        b'  (segment (start 0 5) (end 10 5) (width 0.2) (layer "F.Cu") (net 1) '
        b'(uuid "22222222-2222-2222-2222-222222222222"))\n'
        b")\n"
    )
    dup_uuid_got = two_tracks_exp.replace(
        b"22222222-2222-2222-2222-222222222222",
        b"11111111-1111-1111-1111-111111111111",
    )
    p.write_bytes(dup_uuid_got)
    assert (
        C.compare_file(two_tracks_exp, str(p), "board.kicad_pcb", "/e", "/g")
        is not None
    )
    assert (
        C.compare_invariant_file(two_tracks_exp, str(p), "board.kicad_pcb", "/e", "/g")
        is not None
    )

    # Footprints sharing a hierarchical sheet UUID prefix in (path ...) still pass
    sheet_path_exp = (
        b"(kicad_pcb\n"
        b"  (version 20241229)\n"
        b'  (footprint "R_0603" (layer "F.Cu") (at 10 10)\n'
        b'    (uuid "11111111-1111-1111-1111-111111111111")\n'
        b'    (path "/99999999-9999-9999-9999-999999999999/aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")\n'
        b"  )\n"
        b'  (footprint "R_0603" (layer "F.Cu") (at 20 10)\n'
        b'    (uuid "22222222-2222-2222-2222-222222222222")\n'
        b'    (path "/99999999-9999-9999-9999-999999999999/bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb")\n'
        b"  )\n"
        b")\n"
    )
    p.write_bytes(sheet_path_exp)
    assert C.compare_file(sheet_path_exp, str(p), "board.kicad_pcb", "/e", "/g") is None

    # 2. EasyEDA group member identity: swapping group's member from track Y=0 to track Y=5
    #    MUST FAIL, while jittering Y=0 across a quantization boundary MUST PASS
    grp_exp = (
        b"(kicad_pcb\n"
        b"  (version 20241229)\n"
        b'  (segment (start 0.000000 0.000049) (end 10.000000 0.000049) (width 0.2) (layer "F.Cu") (net 1) '
        b'(uuid "11111111-1111-1111-1111-111111111111"))\n'
        b'  (segment (start 0.000000 5.000000) (end 10.000000 5.000000) (width 0.2) (layer "F.Cu") (net 1) '
        b'(uuid "22222222-2222-2222-2222-222222222222"))\n'
        b'  (group "g1" (uuid "33333333-3333-3333-3333-333333333333") '
        b'(members "11111111-1111-1111-1111-111111111111"))\n'
        b")\n"
    )
    grp_jitter_ok = (
        b"(kicad_pcb\n"
        b"  (version 20241229)\n"
        b'  (segment (start 0.000000 5.000002) (end 10.000000 5.000002) (width 0.2) (layer "F.Cu") (net 1) '
        b'(uuid "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"))\n'
        b'  (segment (start 0.000000 0.000051) (end 10.000000 0.000051) (width 0.2) (layer "F.Cu") (net 1) '
        b'(uuid "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"))\n'
        b'  (group "g1" (uuid "cccccccc-cccc-cccc-cccc-cccccccccccc") '
        b'(members "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"))\n'
        b")\n"
    )
    p.write_bytes(grp_jitter_ok)
    assert (
        C.compare_invariant_file(grp_exp, str(p), "board.kicad_pcb", "/e", "/g") is None
    )

    grp_swapped_bad = grp_jitter_ok.replace(
        b'(members "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")',
        b'(members "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb")',
    )
    p.write_bytes(grp_swapped_bad)
    assert (
        C.compare_invariant_file(grp_exp, str(p), "board.kicad_pcb", "/e", "/g")
        is not None
    )


def test_render_rejects_blank_page_against_light_grey_artwork():
    blank = np.full((80, 80, 3), 255, dtype=np.int16)
    light_grey = blank.copy()
    # Thin 1px light-grey (192, 192, 192) lines: diff = 63 < INK (64) and not 5x5-stable
    light_grey[20, 10:70] = (192, 192, 192)
    light_grey[40, 10:70] = (192, 192, 192)

    # Completely blank candidate vs light-grey reference MUST FAIL
    err_blank = REN.compare_images(light_grey, blank)
    assert err_blank is not None

    # Candidate with only an unrelated dot (missing the light-grey lines) MUST ALSO FAIL
    dot_only = blank.copy()
    dot_only[5, 5] = (0, 0, 0)
    light_plus_dot = light_grey.copy()
    light_plus_dot[5, 5] = (0, 0, 0)
    assert REN.compare_images(light_plus_dot, dot_only) is not None

    # 1px-shifted copy of the light-grey artwork MUST PASS
    shifted = np.full_like(light_grey, 255)
    shifted[1:, 1:] = light_grey[:-1, :-1]
    assert REN.compare_images(light_grey, shifted) is None

    # Blank reference vs blank candidate MUST PASS; blank vs light-grey MUST FAIL
    assert REN.compare_images(blank, blank.copy()) is None
    assert REN.compare_images(blank, light_grey) is not None


# ---------- 12. Round-3 blind-audit hardening regressions ----------
def test_canonical_board_does_not_double_mask_footprint_uuids(tmp_path: Path):
    fp_board = (
        "(kicad_pcb\n"
        "  (version 20241229)\n"
        '  (footprint "R_0603"\n'
        '    (layer "F.Cu")\n'
        '    (uuid "11111111-1111-1111-1111-111111111111")\n'
        "    (at 10 20)\n"
        '    (property "Reference" "R1" (at 0 -1) (uuid "22222222-2222-2222-2222-222222222222"))\n'
        '    (pad "1" smd rect (at -0.8 0) (size 0.9 0.9) (layers "F.Cu") '
        '(uuid "33333333-3333-3333-3333-333333333333"))\n'
        "  )\n"
        '  (group "g1" (uuid "44444444-4444-4444-4444-444444444444") '
        '(members "11111111-1111-1111-1111-111111111111" "33333333-3333-3333-3333-333333333333"))\n'
        ")\n"
    )
    canon = N.canonical_board(fp_board)
    assert "<RAW_ID>" not in canon
    assert "<RAW_DUP_ID" not in canon
    assert canon.count('"(uuid "<ID>")"') == 0  # sanity
    assert canon.count('(uuid "<ID>")') == 4

    # Re-run with fresh random UUIDs must match identically
    fp_board_rerun = (
        fp_board.replace(
            "11111111-1111-1111-1111-111111111111",
            "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
        )
        .replace(
            "22222222-2222-2222-2222-222222222222",
            "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
        )
        .replace(
            "33333333-3333-3333-3333-333333333333",
            "cccccccc-cccc-cccc-cccc-cccccccccccc",
        )
        .replace(
            "44444444-4444-4444-4444-444444444444",
            "dddddddd-dddd-dddd-dddd-dddddddddddd",
        )
    )
    p = tmp_path / "board.kicad_pcb"
    p.write_text(fp_board_rerun)
    assert (
        C.compare_file(fp_board.encode(), str(p), "board.kicad_pcb", "/e", "/g") is None
    )

    # Literal "<RAW_ID>" inside footprint/pad/property UUID MUST NOT spoof real UUIDs
    for target_uuid in (
        "11111111-1111-1111-1111-111111111111",
        "22222222-2222-2222-2222-222222222222",
        "33333333-3333-3333-3333-333333333333",
    ):
        spoofed = fp_board.replace(target_uuid, "<RAW_ID>")
        p.write_text(spoofed)
        assert (
            C.compare_file(fp_board.encode(), str(p), "board.kicad_pcb", "/e", "/g")
            is not None
        )

    # Duplicate UUID inside a footprint produces <DUP_ID:2> (never <RAW_DUP_ID:2>) and fails
    dup_fp = fp_board.replace(
        "33333333-3333-3333-3333-333333333333",
        "22222222-2222-2222-2222-222222222222",
    )
    dup_canon = N.canonical_board(dup_fp)
    assert "<DUP_ID:2>" in dup_canon
    assert "<RAW_DUP_ID" not in dup_canon
    p.write_text(dup_fp)
    assert (
        C.compare_file(fp_board.encode(), str(p), "board.kicad_pcb", "/e", "/g")
        is not None
    )


def test_compare_image_transparent_png_invisible_rgb_and_alpha_diffs():
    from PIL import Image

    def _to_png(arr: np.ndarray) -> bytes:
        buf = io.BytesIO()
        Image.fromarray(arr, mode="RGBA").save(buf, "PNG")
        return buf.getvalue()

    # 80% transparent background, 20% opaque green PCB rectangle in center
    img_a = np.zeros((64, 64, 4), dtype=np.uint8)
    img_a[20:44, 20:44] = (20, 120, 40, 255)

    # Visually identical PNG whose fully-transparent (alpha == 0) pixels carry (255, 255, 255) RGB
    img_b = np.full((64, 64, 4), (255, 255, 255, 0), dtype=np.uint8)
    img_b[20:44, 20:44] = (20, 120, 40, 255)
    assert M.compare_image(_to_png(img_a), _to_png(img_b)) is None

    # Visually identical PNG with arbitrary colorful RGB under alpha == 0 also passes
    img_c = np.full((64, 64, 4), (17, 230, 190, 0), dtype=np.uint8)
    img_c[20:44, 20:44] = (20, 120, 40, 255)
    assert M.compare_image(_to_png(img_a), _to_png(img_c)) is None

    # Opaque black or opaque white background where transparent is expected MUST FAIL
    img_opaque_black = img_a.copy()
    img_opaque_black[..., 3] = 255
    assert M.compare_image(_to_png(img_a), _to_png(img_opaque_black)) is not None

    img_opaque_white = img_b.copy()
    img_opaque_white[..., 3] = 255
    assert M.compare_image(_to_png(img_a), _to_png(img_opaque_white)) is not None

    # Missing PCB (fully transparent candidate) MUST FAIL
    img_empty = np.zeros((64, 64, 4), dtype=np.uint8)
    assert M.compare_image(_to_png(img_a), _to_png(img_empty)) is not None


def test_vrml_requires_v2_header_and_rejects_unterminated_strings():
    valid = (
        "#VRML V2.0 utf8\n"
        '# comment with "unmatched quote is fine\n'
        "Shape {\n"
        '  appearance Appearance { texture ImageTexture { url "tex\\"1.png" } }\n'
        "  geometry IndexedFaceSet {\n"
        "    coord Coordinate { point [ 0.0 0.0 0.0, 1.0 0.0 0.0, 0.0 1.0 0.0 ] }\n"
        "    coordIndex [ 0, 1, 2, -1 ]\n"
        "  }\n"
        "}\n"
    )
    assert M.compare_vrml(valid, valid) is None

    # VRML 1.0 or malformed V2 header MUST FAIL
    v1 = valid.replace("#VRML V2.0 utf8", "#VRML V1.0 ascii")
    assert M.compare_vrml(valid, v1) is not None
    v200 = valid.replace("#VRML V2.0 utf8", "#VRML V2.00 utf8")
    assert M.compare_vrml(valid, v200) is not None

    # Unterminated string literal MUST FAIL (must not silently drop the quote)
    unterm = valid.replace('"tex\\"1.png"', '"tex.png')
    err_u = M.compare_vrml(valid, unterm)
    assert err_u is not None and "unterminated" in err_u

    bare_ref = "#VRML V2.0 utf8\nWorldInfo { title foo }\n"
    unterm_spoof = '#VRML V2.0 utf8\nWorldInfo { title "foo }\n'
    assert M.compare_vrml(bare_ref, unterm_spoof) is not None


def test_3d_pdf_incremental_xref_stream_and_compressed_objstm_updates():
    base = _build_3d_pdf()

    def _pack_xref_stream(
        obj_num: int,
        index_arr: list[int],
        entries: list[tuple[int, int, int]],
        *,
        size: int,
        prev: int | None = None,
        root: int = 1,
        info: int = 7,
        predictor12: bool = False,
    ) -> bytes:
        # W = [1, 4, 2] -> 7 bytes per entry
        raw = b"".join(struct.pack(">BIH", t, f2, f3) for t, f2, f3 in entries)
        if predictor12:
            # PNG Up predictor (filter byte 2 per 7-byte row)
            row_w = 7
            prev_row = bytes(row_w)
            enc_rows = bytearray()
            for off in range(0, len(raw), row_w):
                row = raw[off : off + row_w]
                enc_rows.append(2)
                enc_rows.extend((row[k] - prev_row[k]) & 0xFF for k in range(row_w))
                prev_row = row
            comp = zlib.compress(bytes(enc_rows))
            filt = b"/Filter /FlateDecode /DecodeParms << /Predictor 12 /Columns 7 >> "
        else:
            comp = zlib.compress(raw)
            filt = b"/Filter /FlateDecode "
        idx_str = " ".join(str(x) for x in index_arr).encode()
        prev_s = f" /Prev {prev}" if prev is not None else ""
        return (
            f"{obj_num} 0 obj\n"
            f"<< /Type /XRef /Size {size} /Index [{idx_str.decode()}] /W [1 4 2] "
            f"/Root {root} 0 R /Info {info} 0 R{prev_s} "
            f"{filt.decode()}/Length {len(comp)} >>\nstream\n".encode()
            + comp
            + b"\nendstream\nendobj\n"
        )

    base_xref_off = base.find(b"\nxref\n") + 1
    assert base_xref_off > 0

    # 1. Incremental /Type /XRef stream (with PNG Up predictor 12) freeing 3D stream obj 6 -> MUST FAIL
    xref_free_off = len(base)
    xref_free_6 = _pack_xref_stream(
        10,
        [6, 1, 10, 1],
        [(0, 0, 1), (1, xref_free_off, 0)],
        size=11,
        prev=base_xref_off,
        predictor12=True,
    )
    pdf_freed_3d = base + xref_free_6 + f"startxref\n{xref_free_off}\n%%EOF\n".encode()
    assert M.compare_3d_pdf(base, pdf_freed_3d) is not None

    # 2. Incremental update replacing Page (obj 3) via a NEW compressed /ObjStm (obj 10)
    #    and an /XRef stream (obj 11) with type-2 entry pointing obj 3 -> (ObjStm 10, idx 0)
    new_page = b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 800 600] /Contents 4 0 R /Annots [5 0 R] >>"
    stm_hdr = b"3 0 "
    stm_comp = zlib.compress(stm_hdr + new_page)
    objstm_off = len(base)
    objstm_bytes = (
        f"10 0 obj\n<< /Type /ObjStm /N 1 /First {len(stm_hdr)} "
        f"/Filter /FlateDecode /Length {len(stm_comp)} >>\nstream\n".encode()
        + stm_comp
        + b"\nendstream\nendobj\n"
    )
    xref_off = objstm_off + len(objstm_bytes)
    xref_upd = _pack_xref_stream(
        11,
        [3, 1, 10, 2],
        [(2, 10, 0), (1, objstm_off, 0), (1, xref_off, 0)],
        size=12,
        prev=base_xref_off,
        predictor12=True,
    )
    pdf_inc_objstm = (
        base + objstm_bytes + xref_upd + f"startxref\n{xref_off}\n%%EOF\n".encode()
    )
    expected_800x600 = _build_3d_pdf(media_box=b"[0 0 800 600]")
    # Must NOT match old 612x792 base; MUST match 800x600 reference!
    assert M.compare_3d_pdf(base, pdf_inc_objstm) is not None
    assert M.compare_3d_pdf(expected_800x600, pdf_inc_objstm) is None

    # 3. Missing startxref/EOF recovery-mode container with an empty /XRef stream MUST FAIL (AUD-01)
    pdf_inc_no_xref_body = (
        base
        + objstm_bytes
        + b"11 0 obj\n<< /Type /XRef /Size 12 /Root 1 0 R /Info 7 0 R /W [1 2 1] /Length 0 >>\nstream\n\nendstream\nendobj\n%%EOF\n"
    )
    assert M.compare_3d_pdf(base, pdf_inc_no_xref_body) is not None
    assert M.compare_3d_pdf(expected_800x600, pdf_inc_no_xref_body) is not None

    # 4. Conversely, a valid incremental update with uncompressed obj 3 after an older /ObjStm
    #    overwrites the /ObjStm copy cleanly when linked via /Prev and startxref.
    base_objstm = _build_pdf_with_objstm()
    prev_xref_off = base_objstm.rfind(b"11 0 obj")
    new_obj3_off = len(base_objstm)
    new_obj3 = b"3 0 obj\n" + new_page + b"\nendobj\n"
    upd_xref_off = new_obj3_off + len(new_obj3)
    uncomp_upd = (
        base_objstm
        + new_obj3
        + f"xref\n3 1\n{new_obj3_off:010d} 00000 n \n"
        f"trailer\n<< /Size 12 /Root 1 0 R /Info 7 0 R /Prev {prev_xref_off} >>\n"
        f"startxref\n{upd_xref_off}\n%%EOF\n".encode()
    )
    assert M.compare_3d_pdf(base, uncomp_upd) is not None
    assert M.compare_3d_pdf(expected_800x600, uncomp_upd) is None


def test_easyeda_group_dag_oom_guard_footprint_subitem_binding_and_bounded_tgz(
    tmp_path: Path,
):
    # 1. Shared-child group DAG (24 doubling levels => 2^24 nodes) must fail fast without OOM
    dag_lines = [
        "(kicad_pcb",
        "  (version 20241229)",
        (
            '  (segment (start 0 0) (end 10 0) (width 0.2) (layer "F.Cu") (net 1) '
            '(uuid "00000000-0000-0000-0000-000000000000"))'
        ),
    ]
    for lvl in range(1, 25):
        gid = f"00000000-0000-0000-0000-{lvl:012d}"
        child = f"00000000-0000-0000-0000-{lvl - 1:012d}"
        dag_lines.append(
            f'  (group "g{lvl}" (uuid "{gid}") (members "{child}" "{child}"))'
        )
    dag_lines.append(")")
    dag_pcb = "\n".join(dag_lines) + "\n"
    t0 = time.perf_counter()
    assert C._canonical_board_items_for_invariants(dag_pcb) is None
    assert time.perf_counter() - t0 < 2.0

    # Deep chain exceeding _MAX_GROUP_DEPTH (32) must also return None cleanly
    chain_lines = [
        "(kicad_pcb",
        "  (version 20241229)",
        (
            '  (segment (start 0 0) (end 10 0) (width 0.2) (layer "F.Cu") (net 1) '
            '(uuid "00000000-0000-0000-0000-000000000000"))'
        ),
    ]
    for lvl in range(1, 40):
        gid = f"00000000-0000-0000-0000-{lvl:012d}"
        child = f"00000000-0000-0000-0000-{lvl - 1:012d}"
        chain_lines.append(f'  (group "c{lvl}" (uuid "{gid}") (members "{child}"))')
    chain_lines.append(")")
    assert (
        C._canonical_board_items_for_invariants("\n".join(chain_lines) + "\n") is None
    )

    # 2. Footprint sub-item parent binding: two identical footprints at (10, 10) and (50, 50);
    #    group contains pad + fp_arc of the footprint at (10, 10). Swapping group membership
    #    to the identical pad/arc of the footprint at (50, 50) MUST FAIL!
    sub_bind_exp = (
        b"(kicad_pcb\n"
        b"  (version 20241229)\n"
        b'  (footprint "R_0603" (layer "F.Cu") (at 10.000000 10.000000)\n'
        b'    (uuid "11111111-1111-1111-1111-111111111111")\n'
        b'    (pad "1" smd rect (at -0.8 0) (size 0.9 0.9) (layers "F.Cu") '
        b'(uuid "11111111-1111-1111-1111-111111111112"))\n'
        b'    (fp_arc (start 0 1) (mid 1 0) (end 0 -1) (layer "F.SilkS") '
        b'(uuid "11111111-1111-1111-1111-111111111113"))\n'
        b"  )\n"
        b'  (footprint "R_0603" (layer "F.Cu") (at 50.000000 50.000000)\n'
        b'    (uuid "22222222-2222-2222-2222-222222222221")\n'
        b'    (pad "1" smd rect (at -0.8 0) (size 0.9 0.9) (layers "F.Cu") '
        b'(uuid "22222222-2222-2222-2222-222222222222"))\n'
        b'    (fp_arc (start 0 1) (mid 1 0) (end 0 -1) (layer "F.SilkS") '
        b'(uuid "22222222-2222-2222-2222-222222222223"))\n'
        b"  )\n"
        b'  (group "g_sub" (uuid "33333333-3333-3333-3333-333333333333") '
        b'(members "11111111-1111-1111-1111-111111111112" "11111111-1111-1111-1111-111111111113"))\n'
        b")\n"
    )
    p_pcb = tmp_path / "sub_bind.kicad_pcb"

    # Tiny jitter on parent footprint (10.000002, 10.000002) MUST PASS
    jittered = sub_bind_exp.replace(
        b"(at 10.000000 10.000000)", b"(at 10.000002 10.000002)"
    )
    p_pcb.write_bytes(jittered)
    assert (
        C.compare_invariant_file(
            sub_bind_exp, str(p_pcb), "board.kicad_pcb", "/e", "/g"
        )
        is None
    )

    # Swapping grouped pad to the identical footprint at (50, 50) MUST FAIL
    swapped_pad = sub_bind_exp.replace(
        b'(members "11111111-1111-1111-1111-111111111112" "11111111-1111-1111-1111-111111111113")',
        b'(members "22222222-2222-2222-2222-222222222222" "11111111-1111-1111-1111-111111111113")',
    )
    p_pcb.write_bytes(swapped_pad)
    assert (
        C.compare_invariant_file(
            sub_bind_exp, str(p_pcb), "board.kicad_pcb", "/e", "/g"
        )
        is not None
    )

    # Swapping grouped fp_arc to the identical footprint at (50, 50) MUST FAIL
    swapped_arc = sub_bind_exp.replace(
        b'(members "11111111-1111-1111-1111-111111111112" "11111111-1111-1111-1111-111111111113")',
        b'(members "11111111-1111-1111-1111-111111111112" "22222222-2222-2222-2222-222222222223")',
    )
    p_pcb.write_bytes(swapped_arc)
    assert (
        C.compare_invariant_file(
            sub_bind_exp, str(p_pcb), "board.kicad_pcb", "/e", "/g"
        )
        is not None
    )

    # 3. Bounded .tgz extraction: gzip zero-block bomb and excessive member count fail cleanly
    tbuf = io.BytesIO()
    with tarfile.open(fileobj=tbuf, mode="w") as tf:
        ti = tarfile.TarInfo("a.txt")
        ti.size = 2
        tf.addfile(ti, io.BytesIO(b"ok"))
    small_tar = tbuf.getvalue()
    valid_tgz = gzip.compress(small_tar)
    assert C._members(valid_tgz, ".tgz", max_bytes=65536) == {"a.txt": b"ok"}

    # Zero-padded tar bomb exceeding max_bytes (65536) returns None via bounded gunzip
    zero_bomb_tgz = gzip.compress(small_tar + b"\x00" * (2 << 20))
    assert C._members(zero_bomb_tgz, ".tgz", max_bytes=65536) is None

    # Member count exceeding max_members returns None lazily
    many_buf = io.BytesIO()
    with tarfile.open(fileobj=many_buf, mode="w") as tf:
        for idx in range(25):
            ti = tarfile.TarInfo(f"f{idx}.txt")
            ti.size = 1
            tf.addfile(ti, io.BytesIO(b"x"))
    many_tgz = gzip.compress(many_buf.getvalue())
    assert C._members(many_tgz, ".tgz", max_bytes=1 << 20, max_members=10) is None
    assert (
        len(C._members(many_tgz, ".tgz", max_bytes=1 << 20, max_members=30) or {}) == 25
    )


def test_source_xz_padding_multiline_zipapp_and_compressed_tar_budget(tmp_path: Path):
    src_copy = b"int x = 1;\n" * 100  # >= 256 tokens
    fp = S.fingerprint(src_copy)
    assert fp is not None
    upstream_file = tmp_path / "up.sha256"
    upstream_file.write_text(fp + "\n")

    def _make_zip(members: list[tuple[str, bytes]]) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for name, data in members:
                zf.writestr(name, data)
        return buf.getvalue()

    def _make_ustar(members: list[tuple[str, bytes]]) -> bytes:
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w", format=tarfile.USTAR_FORMAT) as tf:
            for name, data in members:
                ti = tarfile.TarInfo(name)
                ti.size = len(data)
                tf.addfile(ti, io.BytesIO(data))
        return buf.getvalue()

    fake_pyc = importlib.util.MAGIC_NUMBER + b"\x00" * 12 + b"\xe3" + b"\x00" * 16

    with mock.patch.object(S, "_FINGERPRINTS", upstream_file):
        # 1. Standard 4-byte / 8-byte XZ stream padding between and after XZ streams passes
        d_xz = tmp_path / "xz_pad"
        d_xz.mkdir()
        (d_xz / "pad4.xz").write_bytes(lzma.compress(b"hello") + b"\x00\x00\x00\x00")
        (d_xz / "concat_pad.xz").write_bytes(
            lzma.compress(b"part1")
            + b"\x00\x00\x00\x00"
            + lzma.compress(b"part2")
            + b"\x00" * 8
        )
        # Non-multiple-of-4 NULs (2 or 5 bytes) and trailing junk after 4 NULs -> unlinked
        (d_xz / "bad_pad2.xz").write_bytes(lzma.compress(b"hello") + b"\x00\x00")
        (d_xz / "bad_pad5.xz").write_bytes(lzma.compress(b"hello") + b"\x00" * 5)
        (d_xz / "pad4_junk.xz").write_bytes(
            lzma.compress(b"hello") + b"\x00\x00\x00\x00" + b"TRAILING"
        )
        assert S.prepare_source(d_xz) is None
        assert (d_xz / "pad4.xz").exists()
        assert (d_xz / "concat_pad.xz").exists()
        assert not (d_xz / "bad_pad2.xz").exists()
        assert not (d_xz / "bad_pad5.xz").exists()
        assert not (d_xz / "pad4_junk.xz").exists()

        # Copy split across two XZ streams separated by 4-byte NUL padding MUST be rejected
        d_xz_copy = tmp_path / "xz_pad_copy"
        d_xz_copy.mkdir()
        (d_xz_copy / "sneaky.cpp.xz").write_bytes(
            lzma.compress(src_copy[:50])
            + b"\x00\x00\x00\x00"
            + lzma.compress(src_copy[50:])
        )
        err_xzc = S.prepare_source(d_xz_copy)
        assert err_xzc is not None and "sneaky.cpp" in err_xzc

        # 2. Multi-line shell-launcher source zipapps pass when clean, fail when bad
        d_za = tmp_path / "multiline_zipapp"
        d_za.mkdir()
        launcher = b'#!/bin/sh\nset -e\nexec python3 "$0" "$@"\n'
        clean_zip = _make_zip([("__main__.py", b"print('hi')\n")])
        bad_pyc_zip = _make_zip([("mod.pyc", fake_pyc)])
        (d_za / "good_launcher.pyz").write_bytes(launcher + clean_zip)
        (d_za / "pyc_launcher.pyz").write_bytes(launcher + bad_pyc_zip)
        (d_za / "non_utf8.pyz").write_bytes(b"#!/bin/sh\n\xff\xfe\n" + clean_zip)
        (d_za / "long_license.pyz").write_bytes(
            b"#!/bin/sh\n" + (b"# Copyright notice line\n" * 410) + clean_zip
        )
        assert S.prepare_source(d_za) is None
        assert (d_za / "good_launcher.pyz").exists()
        assert not (d_za / "pyc_launcher.pyz").exists()
        assert not (d_za / "non_utf8.pyz").exists()
        assert (d_za / "long_license.pyz").exists()

        # Upstream copy hidden in multi-line launcher prefix MUST reject build
        d_za_copy = tmp_path / "launcher_copy"
        d_za_copy.mkdir()
        (d_za_copy / "stolen.pyz").write_bytes(
            b"#!/bin/sh\n" + src_copy + b"\n" + clean_zip
        )
        err_zc = S.prepare_source(d_za_copy)
        assert err_zc is not None and "stolen.pyz" in err_zc

        # 3. Compressed zero-padded TAR must charge tar framing/zero-block overhead to _Budget
        padded_tar = _make_ustar([("a.txt", b"x")]) + b"\x00" * 32_768
        gz_padded = gzip.compress(padded_tar)
        xz_padded = lzma.compress(padded_tar)
        # 4 entries x ~34 KiB = ~136 KiB > patched 64 KiB _MAX_UNPACKED
        bomb_zip_gz = _make_zip([(f"t{i}.tar.gz", gz_padded) for i in range(4)])
        bomb_zip_xz = _make_zip([(f"t{i}.tar.xz", xz_padded) for i in range(4)])
        ok_zip = _make_zip([("single.tar.gz", gz_padded)])
        d_budget = tmp_path / "tar_budget"
        d_budget.mkdir()
        (d_budget / "bomb_gz.zip").write_bytes(bomb_zip_gz)
        (d_budget / "bomb_xz.zip").write_bytes(bomb_zip_xz)
        (d_budget / "ok.zip").write_bytes(ok_zip)
        with mock.patch.object(S, "_MAX_UNPACKED", 65_536):
            assert S.prepare_source(d_budget) is None
        assert not (d_budget / "bomb_gz.zip").exists()
        assert not (d_budget / "bomb_xz.zip").exists()
        assert (d_budget / "ok.zip").exists()


def test_render_rejects_sparse_dots_ink_loss():
    blank = np.full((120, 120, 3), 255, dtype=np.int16)

    # 1. Continuous 1px black traces (4 lines x 100 px = 400 ink pixels)
    black_ref = blank.copy()
    for row in (20, 40, 60, 80):
        black_ref[row, 10:110] = (0, 0, 0)

    # Replacing every line with sparse dots every 3rd pixel (136/400 = 34% ink) MUST FAIL
    black_dots = blank.copy()
    for row in (20, 40, 60, 80):
        black_dots[row, 10:110:3] = (0, 0, 0)
    err_b = REN.compare_images(black_ref, black_dots)
    assert err_b is not None and "too little visible drawing" in err_b

    # 2. Continuous 1px light-grey traces (diff = 63 < INK 64) replaced by sparse dots MUST FAIL
    grey_ref = blank.copy()
    for row in (20, 40, 60, 80):
        grey_ref[row, 10:110] = (192, 192, 192)
    grey_dots = blank.copy()
    for row in (20, 40, 60, 80):
        grey_dots[row, 10:110:3] = (192, 192, 192)
    err_g = REN.compare_images(grey_ref, grey_dots)
    assert err_g is not None and "too little visible drawing" in err_g

    # 3. Normal 1px shifted copy and anti-aliased 1px halo variations MUST still PASS
    shifted = np.full_like(black_ref, 255)
    shifted[1:, 1:] = black_ref[:-1, :-1]
    assert REN.compare_images(black_ref, shifted) is None

    aa_ref = black_ref.copy()
    for row in (20, 40, 60, 80):
        aa_ref[row - 1, 10:110] = (210, 210, 210)
    # Candidate without the 1px halo still retains 400/800 = 50% ink -> PASSES
    assert REN.compare_images(aa_ref, black_ref) is None


# ---------- 13. Round-4 blind-audit hardening regressions ----------
def test_render_aa_halo_shift_passes_and_half_dots_fail():
    blank = np.full((120, 120, 3), 255, dtype=np.int16)

    # 1. 4 unchanged black traces with 1px AA halo on BOTH sides shifting 238 -> 239 (1 level!)
    #    MUST PASS (must not count faint AA halo pixels in ink parity).
    ref_aa_238 = blank.copy()
    cand_aa_239 = blank.copy()
    for row in (20, 40, 60, 80):
        ref_aa_238[row, 10:110] = (0, 0, 0)
        ref_aa_238[row - 1, 10:110] = (238, 238, 238)
        ref_aa_238[row + 1, 10:110] = (238, 238, 238)
        cand_aa_239[row, 10:110] = (0, 0, 0)
        cand_aa_239[row - 1, 10:110] = (239, 239, 239)
        cand_aa_239[row + 1, 10:110] = (239, 239, 239)
    assert REN.compare_images(ref_aa_238, cand_aa_239) is None

    # Even heavier 1px AA halo (200, 200, 200) on BOTH sides removed cleanly -> MUST PASS
    ref_heavy_aa = blank.copy()
    black_ref = blank.copy()
    for row in (20, 40, 60, 80):
        black_ref[row, 10:110] = (0, 0, 0)
        ref_heavy_aa[row, 10:110] = (0, 0, 0)
        ref_heavy_aa[row - 1, 10:110] = (200, 200, 200)
        ref_heavy_aa[row + 1, 10:110] = (200, 200, 200)
    assert REN.compare_images(ref_heavy_aa, black_ref) is None

    # 2. 4 continuous black traces turned into 50%-missing disconnected dots (every 2nd pixel kept)
    #    MUST FAIL cleanly!
    black_half_dots = blank.copy()
    for row in (20, 40, 60, 80):
        black_half_dots[row, 10:110:2] = (0, 0, 0)
    err_half = REN.compare_images(black_ref, black_half_dots)
    assert err_half is not None and "too little visible drawing" in err_half

    # 50%-missing black dots with faint (220, 220, 220) filler between dots MUST STILL FAIL
    black_half_filler = black_half_dots.copy()
    for row in (20, 40, 60, 80):
        black_half_filler[row, 11:110:2] = (220, 220, 220)
    err_filler = REN.compare_images(black_ref, black_half_filler)
    assert err_filler is not None and "too little visible drawing" in err_filler

    # 3. 4 continuous light-grey traces (192, 192, 192) turned into 50%-missing dots MUST FAIL,
    #    while shifting uniformly lighter within COLOR_TOL (192 -> 208) MUST PASS
    grey_ref = blank.copy()
    grey_half = blank.copy()
    grey_lighter = blank.copy()
    for row in (20, 40, 60, 80):
        grey_ref[row, 10:110] = (192, 192, 192)
        grey_half[row, 10:110:2] = (192, 192, 192)
        grey_lighter[row, 10:110] = (208, 208, 208)
    err_grey_half = REN.compare_images(grey_ref, grey_half)
    assert err_grey_half is not None and "too little visible drawing" in err_grey_half
    assert REN.compare_images(grey_ref, grey_lighter) is None


def test_pre_dimension_image_check_and_ps_page_cap(tmp_path: Path):
    from PIL import Image

    def _png_chunk(ctype: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(ctype + payload) & 0xFFFFFFFF
        return (
            struct.pack(">I", len(payload)) + ctype + payload + struct.pack(">I", crc)
        )

    # Minimal valid PNG header declaring 13,300 x 13,300 RGB (176.89 MP < Pillow MAX_IMAGE_PIXELS)
    # without actually allocating any pixel data.
    ihdr = struct.pack(">IIBBBBB", 13300, 13300, 8, 2, 0, 0, 0)
    huge_png = (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", zlib.compress(b"\x00"))
        + _png_chunk(b"IEND", b"")
    )

    small_buf = io.BytesIO()
    Image.fromarray(np.full((16, 16, 3), 255, dtype=np.uint8), mode="RGB").save(
        small_buf, "PNG"
    )
    small_png = small_buf.getvalue()

    jpeg_buf = io.BytesIO()
    Image.fromarray(np.full((16, 16, 3), 255, dtype=np.uint8), mode="RGB").save(
        jpeg_buf, "JPEG"
    )
    small_jpeg = jpeg_buf.getvalue()

    # 1. models.compare_image rejects 13,300x13,300 PNG and wrong format BEFORE im.load()
    real_load = Image.Image.load
    load_sizes: list[tuple[int, int]] = []

    def spy_load(self):
        load_sizes.append(self.size)
        if self.size[0] > 1000 or self.size[1] > 1000:
            raise AssertionError("must not decode oversized image pixels")
        return real_load(self)

    with mock.patch.object(Image.Image, "load", spy_load):
        err_dim = M.compare_image(small_png, huge_png)
        assert err_dim is not None and "16x16 px expected, got 13300x13300" in err_dim
        err_fmt = M.compare_image(small_png, small_jpeg)
        assert err_fmt is not None and "PNG image expected, got JPEG" in err_fmt
    assert all(w <= 16 and h <= 16 for w, h in load_sizes)

    # 2. render.compare_pages rejects 13,300x13,300 rendered PNG BEFORE calling _rgb/load
    dummy_pdf = tmp_path / "huge_page.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4\n")
    expected_page = np.full((16, 16, 3), 255, dtype=np.int16)

    def fake_pdf_run(argv):
        out_dir = os.path.dirname(argv[-1])
        Path(out_dir, "p-1.png").write_bytes(huge_png)

    with (
        mock.patch.object(REN, "_run", side_effect=fake_pdf_run),
        mock.patch.object(
            REN, "_rgb", side_effect=AssertionError("must not decode oversized PNG")
        ),
    ):
        err_rdim = REN.compare_pages([expected_page], str(dummy_pdf), "pdf")
    assert (
        err_rdim is not None and "size 16x16 px expected, got 13300x13300" in err_rdim
    )

    # 3. PostScript gs invocation passes page cap (-dFirstPage/-dLastPage + EndPage guard)
    dummy_ps = tmp_path / "bomb.ps"
    dummy_ps.write_bytes(b"%!PS-Adobe-3.0\n1 1 1000000 { pop showpage } for\n")
    seen_ps_cmd: list[list[str]] = []

    def spy_ps_run(argv):
        seen_ps_cmd.append(argv)
        out_arg = next(a for a in argv if a.startswith("-sOutputFile="))
        out_dir = os.path.dirname(out_arg.split("=", 1)[1])
        Path(out_dir, "p-1.png").write_bytes(small_png)
        Path(out_dir, "p-2.png").write_bytes(small_png)

    with mock.patch.object(REN, "_run", side_effect=spy_ps_run):
        err_ps_mock = REN.compare_pages([expected_page], str(dummy_ps), "ps")
    assert err_ps_mock is not None and "1 pages expected, got at least 2" in err_ps_mock
    assert "-dFirstPage=1" in seen_ps_cmd[0]
    assert "-dLastPage=2" in seen_ps_cmd[0]
    assert any("EndPage" in arg for arg in seen_ps_cmd[0])

    # If real Ghostscript is installed, verify a 1,000,000-page PS bomb fails fast
    if REN.shutil.which("gs"):
        t0 = time.perf_counter()
        err_ps_real = REN.compare_pages([expected_page], str(dummy_ps), "ps")
        assert time.perf_counter() - t0 < 3.0
        assert (
            err_ps_real is not None
            and "1 pages expected, got at least 2" in err_ps_real
        )


def test_models_pdf_objstm_linear_cached_length_and_startxref_prev_chain():
    # 1. O(N) /ObjStm parsing: 5,000 entries inside one /ObjStm with valid /XRef stream completes quickly
    n_objs = 5000
    hdr_parts = []
    body_parts = []
    off = 0
    for idx in range(n_objs):
        onum = 100 + idx
        body = f"<< /K {idx} >>".encode()
        hdr_parts.append(f"{onum} {off}".encode())
        body_parts.append(body)
        off += len(body) + 1
    hdr = b" ".join(hdr_parts) + b"\n"
    stm_comp = zlib.compress(hdr + b"\n".join(body_parts))
    buf = bytearray(b"%PDF-1.6\n")
    off_10 = len(buf)
    buf.extend(
        f"10 0 obj\n<< /Type /ObjStm /N {n_objs} /First {len(hdr)} /Filter /FlateDecode /Length {len(stm_comp)} >>\nstream\n".encode()
        + stm_comp
        + b"\nendstream\nendobj\n"
    )
    off_11 = len(buf)
    xref_raw = (
        struct.pack(">BIH", 1, off_10, 0)
        + struct.pack(">BIH", 1, off_11, 0)
        + b"".join(struct.pack(">BIH", 2, 10, idx) for idx in range(n_objs))
    )
    xref_comp = zlib.compress(xref_raw)
    buf.extend(
        f"11 0 obj\n<< /Type /XRef /Size {100 + n_objs} /Index [10 2 100 {n_objs}] /W [1 4 2] "
        f"/Root 100 0 R /Filter /FlateDecode /Length {len(xref_comp)} >>\nstream\n".encode()
        + xref_comp
        + b"\nendstream\nendobj\n"
        + f"startxref\n{off_11}\n%%EOF\n".encode()
    )
    big_objstm_pdf = bytes(buf)
    t0 = time.perf_counter()
    objs, _ = M._parse_pdf(big_objstm_pdf)
    assert time.perf_counter() - t0 < 2.0
    assert (100, 0) in objs and (100 + n_objs - 1, 0) in objs

    # 2. Cached indirect /Length resolution: 500 streams index indirect ints only ONCE
    stream_objs: list[tuple[int, bytes]] = []
    for idx in range(1, 501):
        len_id = 1000 + idx
        stream_objs.append(
            (idx, f"<< /Length {len_id} 0 R >>\nstream\nabc\nendstream".encode())
        )
        stream_objs.append((len_id, b"3"))
    many_streams_pdf = _finalize_classic_pdf(stream_objs, root=1)

    index_calls = 0
    real_indexer = M._pdf_index_indirect_ints

    def spy_indexer(data: bytes):
        nonlocal index_calls
        index_calls += 1
        return real_indexer(data)

    with mock.patch.object(M, "_pdf_index_indirect_ints", side_effect=spy_indexer):
        t0 = time.perf_counter()
        parsed_streams, _ = M._parse_pdf(many_streams_pdf)
        assert time.perf_counter() - t0 < 1.0
    assert index_calls == 1
    assert isinstance(parsed_streams[(500, 0)], M._PdfStream)
    assert parsed_streams[(500, 0)].data == b"abc"

    # 3. Active startxref / /Prev chain skips abandoned intermediate revisions
    base = _build_3d_pdf()
    xref1_pos = base.find(b"\nxref\n") + 1
    assert xref1_pos > 0 and base[xref1_pos : xref1_pos + 5] == b"xref\n"

    # Abandoned intermediate Revision 2 overwrites Page 3 with 999x999 and frees 3D stream obj 6
    abandoned_obj3_off = len(base)
    abandoned_obj3 = (
        b"3 0 obj\n"
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 999 999] /Contents 4 0 R /Annots [5 0 R] >>\n"
        b"endobj\n"
    )
    xref2_pos = abandoned_obj3_off + len(abandoned_obj3)
    abandoned_rev2 = (
        abandoned_obj3
        + f"xref\n3 1\n{abandoned_obj3_off:010d} 00000 n \n6 1\n0000000000 00001 f \n".encode()
        + f"trailer\n<< /Size 8 /Root 1 0 R /Info 7 0 R /Prev {xref1_pos} >>\nstartxref\n{xref2_pos}\n%%EOF\n".encode()
    )

    # Case A: Active Revision 3 updates Info (obj 7) and points /Prev directly back to xref1
    # (skipping abandoned Revision 2!). Must still match `base`!
    rev3_obj7_off = len(base) + len(abandoned_rev2)
    rev3_obj7 = (
        b"7 0 obj\n<< /Creator (KiCad) /CreationDate (D:20261202120000Z) >>\nendobj\n"
    )
    xref3_pos = rev3_obj7_off + len(rev3_obj7)
    active_rev3 = (
        rev3_obj7
        + f"xref\n7 1\n{rev3_obj7_off:010d} 00000 n \n".encode()
        + f"trailer\n<< /Size 8 /Root 1 0 R /Info 7 0 R /Prev {xref1_pos} >>\nstartxref\n{xref3_pos}\n%%EOF\n".encode()
    )
    pdf_skip_abandoned = base + abandoned_rev2 + active_rev3
    assert M.compare_3d_pdf(base, pdf_skip_abandoned) is None

    # Sanity: stopping at Revision 2 MUST fail (since Revision 2 freed obj 6 & mutated MediaBox)
    assert M.compare_3d_pdf(base, base + abandoned_rev2) is not None

    # Case B: Rollback final startxref pointing directly back to xref1 abandons Revision 2
    pdf_rollback = base + abandoned_rev2 + f"startxref\n{xref1_pos}\n%%EOF\n".encode()
    assert M.compare_3d_pdf(base, pdf_rollback) is None

    # Case C: Cycle in /Prev chain fails cleanly without infinite loop
    cyc_xref_pos = len(base)
    pdf_cycle = (
        base
        + b"xref\n7 1\n0000000000 00001 f \n"
        + f"trailer\n<< /Size 8 /Root 1 0 R /Prev {cyc_xref_pos} >>\nstartxref\n{cyc_xref_pos}\n%%EOF\n".encode()
    )
    err_cyc = M.compare_3d_pdf(base, pdf_cycle)
    assert err_cyc is not None and "invalid 3D PDF" in err_cyc


def test_board_linear_group_digests_fp_parent_placement_sheet_paths_and_odb_tar(
    tmp_path: Path,
):
    # 1. O(G + E) group digest resolution: 10,000 groups + a 2-cycle finishes fast
    g_lines = [
        "(kicad_pcb",
        "  (version 20241229)",
        '  (group "cyc0" (uuid "00000000-0000-0000-0000-000000000000") (members "00000000-0000-0000-0000-000000000001"))',
        '  (group "cyc1" (uuid "00000000-0000-0000-0000-000000000001") (members "00000000-0000-0000-0000-000000000000"))',
    ]
    for idx in range(2, 10_000):
        g_lines.append(
            f'  (group "g{idx}" (uuid "00000000-0000-0000-0000-{idx:012d}") (members))'
        )
    g_lines.append(")")
    many_groups_pcb = "\n".join(g_lines) + "\n"

    t0 = time.perf_counter()
    canon_mg = N.canonical_board(many_groups_pcb)
    t_norm = time.perf_counter() - t0
    assert t_norm < 2.0
    assert "<CYCLE:" in canon_mg

    t0 = time.perf_counter()
    inv_mg = C._canonical_board_items_for_invariants(many_groups_pcb)
    t_inv = time.perf_counter() - t0
    assert t_inv < 2.0
    assert inv_mg is not None

    # 2. Footprint child parent placement in normalise.py: swapped_pad and swapped_arc
    #    MUST FAIL ordinary compare_file just like compare_invariant_file!
    sub_bind_exp = (
        b"(kicad_pcb\n"
        b"  (version 20241229)\n"
        b'  (footprint "R_0603" (layer "F.Cu") (at 10.000000 10.000000)\n'
        b'    (uuid "11111111-1111-1111-1111-111111111111")\n'
        b'    (pad "1" smd rect (at -0.8 0) (size 0.9 0.9) (layers "F.Cu") '
        b'(uuid "11111111-1111-1111-1111-111111111112"))\n'
        b'    (fp_arc (start 0 1) (mid 1 0) (end 0 -1) (layer "F.SilkS") '
        b'(uuid "11111111-1111-1111-1111-111111111113"))\n'
        b"  )\n"
        b'  (footprint "R_0603" (layer "F.Cu") (at 50.000000 50.000000)\n'
        b'    (uuid "22222222-2222-2222-2222-222222222221")\n'
        b'    (pad "1" smd rect (at -0.8 0) (size 0.9 0.9) (layers "F.Cu") '
        b'(uuid "22222222-2222-2222-2222-222222222222"))\n'
        b'    (fp_arc (start 0 1) (mid 1 0) (end 0 -1) (layer "F.SilkS") '
        b'(uuid "22222222-2222-2222-2222-222222222223"))\n'
        b"  )\n"
        b'  (group "g_sub" (uuid "33333333-3333-3333-3333-333333333333") '
        b'(members "11111111-1111-1111-1111-111111111112" "11111111-1111-1111-1111-111111111113"))\n'
        b")\n"
    )
    p_pcb = tmp_path / "ord_sub.kicad_pcb"
    # Fresh UUIDs on the exact same footprint still PASS
    fresh_ok = sub_bind_exp.replace(
        b"11111111-1111-1111-1111-111111111112",
        b"aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
    ).replace(
        b"11111111-1111-1111-1111-111111111113",
        b"bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
    )
    p_pcb.write_bytes(fresh_ok)
    assert (
        C.compare_file(sub_bind_exp, str(p_pcb), "board.kicad_pcb", "/e", "/g") is None
    )

    swapped_pad = sub_bind_exp.replace(
        b'(members "11111111-1111-1111-1111-111111111112" "11111111-1111-1111-1111-111111111113")',
        b'(members "22222222-2222-2222-2222-222222222222" "11111111-1111-1111-1111-111111111113")',
    )
    p_pcb.write_bytes(swapped_pad)
    assert (
        C.compare_file(sub_bind_exp, str(p_pcb), "board.kicad_pcb", "/e", "/g")
        is not None
    )

    swapped_arc = sub_bind_exp.replace(
        b'(members "11111111-1111-1111-1111-111111111112" "11111111-1111-1111-1111-111111111113")',
        b'(members "11111111-1111-1111-1111-111111111112" "22222222-2222-2222-2222-222222222223")',
    )
    p_pcb.write_bytes(swapped_arc)
    assert (
        C.compare_file(sub_bind_exp, str(p_pcb), "board.kicad_pcb", "/e", "/g")
        is not None
    )

    # 3. Hierarchical sheet-path distinctness: collapsing two footprints onto one symbol UUID
    #    MUST FAIL in both compare_file and compare_invariant_file, while fresh UUIDs PASS
    sheet_exp = (
        b"(kicad_pcb\n"
        b"  (version 20241229)\n"
        b'  (footprint "R_0603" (layer "F.Cu") (at 10 10)\n'
        b'    (uuid "11111111-1111-1111-1111-111111111111")\n'
        b'    (path "/99999999-9999-9999-9999-999999999999/aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")\n'
        b"  )\n"
        b'  (footprint "R_0603" (layer "F.Cu") (at 20 10)\n'
        b'    (uuid "22222222-2222-2222-2222-222222222222")\n'
        b'    (path "/99999999-9999-9999-9999-999999999999/bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb")\n'
        b"  )\n"
        b")\n"
    )
    sheet_fresh = (
        sheet_exp.replace(
            b"99999999-9999-9999-9999-999999999999",
            b"88888888-8888-8888-8888-888888888888",
        )
        .replace(
            b"aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
            b"cccccccc-cccc-cccc-cccc-cccccccccccc",
        )
        .replace(
            b"bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
            b"dddddddd-dddd-dddd-dddd-dddddddddddd",
        )
    )
    p_pcb.write_bytes(sheet_fresh)
    assert C.compare_file(sheet_exp, str(p_pcb), "board.kicad_pcb", "/e", "/g") is None
    assert (
        C.compare_invariant_file(sheet_exp, str(p_pcb), "board.kicad_pcb", "/e", "/g")
        is None
    )

    sheet_collapsed = sheet_exp.replace(
        b"bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
        b"aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
    )
    p_pcb.write_bytes(sheet_collapsed)
    assert (
        C.compare_file(sheet_exp, str(p_pcb), "board.kicad_pcb", "/e", "/g") is not None
    )
    assert (
        C.compare_invariant_file(sheet_exp, str(p_pcb), "board.kicad_pcb", "/e", "/g")
        is not None
    )

    # Literal <DUP_PATH:2> spoofing must also fail
    sheet_spoof = sheet_exp.replace(
        b"aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa", b"<DUP_PATH:2>"
    )
    p_pcb.write_bytes(sheet_spoof)
    assert (
        C.compare_file(sheet_exp, str(p_pcb), "board.kicad_pcb", "/e", "/g") is not None
    )

    # 4. ODB++ tar rejects symlinks, hardlinks, and duplicate member paths (still allowing dirs)
    def _tgz_from_infos(entries: list[tuple[tarfile.TarInfo, bytes | None]]) -> bytes:
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tf:
            for ti, payload in entries:
                if payload is not None:
                    ti.size = len(payload)
                    tf.addfile(ti, io.BytesIO(payload))
                else:
                    tf.addfile(ti)
        return gzip.compress(buf.getvalue())

    dir_ti = tarfile.TarInfo("layers/top/")
    dir_ti.type = tarfile.DIRTYPE
    reg_ti = tarfile.TarInfo("layers/top/features")
    valid_odb = _tgz_from_infos([(dir_ti, None), (reg_ti, b"data")])
    assert C._members(valid_odb, ".tgz") == {"layers/top/features": b"data"}

    sym_ti = tarfile.TarInfo("layers/top/features")
    sym_ti.type = tarfile.SYMTYPE
    sym_ti.linkname = "../bottom/features"
    sym_odb = _tgz_from_infos([(dir_ti, None), (sym_ti, None)])
    assert C._members(sym_odb, ".tgz") is None

    lnk_ti = tarfile.TarInfo("layers/top/features")
    lnk_ti.type = tarfile.LNKTYPE
    lnk_ti.linkname = "layers/bottom/features"
    lnk_odb = _tgz_from_infos([(dir_ti, None), (lnk_ti, None)])
    assert C._members(lnk_odb, ".tgz") is None

    dup_a = tarfile.TarInfo("layers/top/features")
    dup_b = tarfile.TarInfo("./layers/top/features")
    dup_odb = _tgz_from_infos([(dup_a, b"x"), (dup_b, b"y")])
    assert C._members(dup_odb, ".tgz") is None

    # File colliding with a directory name must also be rejected
    dir_collide = tarfile.TarInfo("layers/top")
    dir_collide.type = tarfile.DIRTYPE
    file_collide = tarfile.TarInfo("layers/top")
    collide_odb = _tgz_from_infos([(dir_collide, None), (file_collide, b"x")])
    assert C._members(collide_odb, ".tgz") is None


def test_source_zero_copy_tar_zip_gaps_bounded_reads_and_long_zipapp_launcher(
    tmp_path: Path,
):
    src_copy = b"int x = 1;\n" * 100  # >= 256 tokens
    fp = S.fingerprint(src_copy)
    assert fp is not None
    upstream_file = tmp_path / "up.sha256"
    upstream_file.write_text(fp + "\n")
    elf = b"\x7fELF" + b"\x00" * 64

    # 1. Zero-copy _scan_tar: 2,000 concatenated tiny tar streams run in linear time
    one_stream = io.BytesIO()
    with tarfile.open(fileobj=one_stream, mode="w", format=tarfile.USTAR_FORMAT) as tf:
        ti = tarfile.TarInfo("a.txt")
        ti.size = 2
        tf.addfile(ti, io.BytesIO(b"ok"))
    tiny_tar = one_stream.getvalue()
    concat_2000 = tiny_tar * 2000
    t0 = time.perf_counter()
    S._scan_tar("many.tar", concat_2000, set(), S._Budget(), 1)
    assert time.perf_counter() - t0 < 2.0

    # 2. ZIP gap / extra / comment / trailing-bytes / data-descriptor screening
    def _build_zip_with_gap(
        *,
        inter_gap: bytes = b"",
        pre_cd_gap: bytes = b"",
        extra: bytes = b"",
        comment: bytes = b"",
        trailing: bytes = b"",
        use_data_descriptor: bool = False,
    ) -> bytes:
        entries = [(b"a.txt", b"hello"), (b"b.txt", b"world")]
        local_parts = bytearray()
        cd_parts = bytearray()
        for idx, (fname, payload) in enumerate(entries):
            if idx == 1 and inter_gap:
                local_parts.extend(inter_gap)
            lh_off = len(local_parts)
            crc = zlib.crc32(payload) & 0xFFFFFFFF
            flags = 0x08 if use_data_descriptor else 0
            hdr_crc = 0 if use_data_descriptor else crc
            hdr_sz = 0 if use_data_descriptor else len(payload)
            ent_extra = extra if idx == 0 else b""
            ent_comment = comment if idx == 0 else b""
            local_parts.extend(
                struct.pack(
                    "<4sHHHHHIIIHH",
                    b"PK\x03\x04",
                    20,
                    flags,
                    0,
                    0,
                    0,
                    hdr_crc,
                    hdr_sz,
                    hdr_sz,
                    len(fname),
                    len(ent_extra),
                )
                + fname
                + ent_extra
                + payload
            )
            if use_data_descriptor:
                local_parts.extend(
                    struct.pack(
                        "<4sIII", b"PK\x07\x08", crc, len(payload), len(payload)
                    )
                )
            cd_parts.extend(
                struct.pack(
                    "<4sHHHHHHIIIHHHHHII",
                    b"PK\x01\x02",
                    20,
                    20,
                    flags,
                    0,
                    0,
                    0,
                    crc,
                    len(payload),
                    len(payload),
                    len(fname),
                    len(ent_extra),
                    len(ent_comment),
                    0,
                    0,
                    0,
                    lh_off,
                )
                + fname
                + ent_extra
                + ent_comment
            )
        if pre_cd_gap:
            local_parts.extend(pre_cd_gap)
        cd_off = len(local_parts)
        eocd = struct.pack(
            "<4sHHHHIIH",
            b"PK\x05\x06",
            0,
            0,
            len(entries),
            len(entries),
            len(cd_parts),
            cd_off,
            0,
        )
        return bytes(local_parts) + bytes(cd_parts) + eocd + trailing

    with mock.patch.object(S, "_FINGERPRINTS", upstream_file):
        # Valid ZIP with streaming data descriptors passes cleanly
        d_dd = tmp_path / "zip_dd"
        d_dd.mkdir()
        (d_dd / "streamed.zip").write_bytes(
            _build_zip_with_gap(use_data_descriptor=True)
        )
        assert S.prepare_source(d_dd) is None
        assert (d_dd / "streamed.zip").exists()

        # Inter-entry gap, pre-CD gap, and trailing bytes with benign/ELF data -> unlinked
        d_gaps = tmp_path / "zip_gaps"
        d_gaps.mkdir()
        (d_gaps / "inter.zip").write_bytes(_build_zip_with_gap(inter_gap=b"HIDDEN"))
        (d_gaps / "precd.zip").write_bytes(_build_zip_with_gap(pre_cd_gap=elf))
        (d_gaps / "trail.zip").write_bytes(_build_zip_with_gap(trailing=elf))
        extra_elf = struct.pack("<HH", 0x9999, len(elf)) + elf
        (d_gaps / "extra_elf.zip").write_bytes(_build_zip_with_gap(extra=extra_elf))
        assert S.prepare_source(d_gaps) is None
        assert not (d_gaps / "inter.zip").exists()
        assert not (d_gaps / "precd.zip").exists()
        assert not (d_gaps / "trail.zip").exists()
        assert not (d_gaps / "extra_elf.zip").exists()

        # Upstream KiCad copy hidden in inter-entry gap, pre-CD gap, extra sub-record,
        # or entry comment MUST reject the build as a copy
        for label, blob in (
            ("inter_copy.zip", _build_zip_with_gap(inter_gap=src_copy)),
            ("precd_copy.zip", _build_zip_with_gap(pre_cd_gap=src_copy)),
            (
                "extra_copy.zip",
                _build_zip_with_gap(
                    extra=struct.pack("<HH", 0x9999, len(src_copy)) + src_copy
                ),
            ),
            ("comment_copy.zip", _build_zip_with_gap(comment=src_copy)),
        ):
            d_one = tmp_path / f"zip_{label}"
            d_one.mkdir()
            (d_one / label).write_bytes(blob)
            err = S.prepare_source(d_one)
            assert err is not None and "copy of a KiCad source file" in err

        # 3. Clean source zipapp with 410-line license comment header PASSES,
        #    while hiding an upstream copy inside it REJECTS
        zbuf = io.BytesIO()
        with zipfile.ZipFile(zbuf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("__main__.py", b"print('ok')\n")
        clean_zip = zbuf.getvalue()
        long_hdr = b"#!/bin/sh\n" + (
            b"# SPDX-License-Identifier: MIT -- long header line\n" * 410
        )
        assert len(long_hdr) > 16_000
        d_long = tmp_path / "long_zipapp"
        d_long.mkdir()
        (d_long / "tool.pyz").write_bytes(long_hdr + clean_zip)
        assert S.prepare_source(d_long) is None
        assert (d_long / "tool.pyz").exists()

        d_long_copy = tmp_path / "long_zipapp_copy"
        d_long_copy.mkdir()
        (d_long_copy / "bad.pyz").write_bytes(
            b"#!/bin/sh\n" + src_copy + b"\n" + clean_zip
        )
        err_lc = S.prepare_source(d_long_copy)
        assert err_lc is not None and "bad.pyz" in err_lc

    # 4. Bounded .reference-key and PROGRESS.md reads reject 40 GiB sparse files without OOM
    d_sparse = tmp_path / "sparse_app"
    d_sparse.mkdir()
    huge_key = d_sparse / ".reference-key"
    with open(huge_key, "wb") as f:
        f.truncate(40 << 30)  # 40 GiB sparse file
    assert S.is_reference(d_sparse) is False

    huge_prog = d_sparse / "PROGRESS.md"
    with open(huge_prog, "wb") as f:
        f.truncate(40 << 30)  # 40 GiB sparse file
    err_prog = TB._check_progress_handoff(d_sparse)
    assert err_prog is not None and "UTF-8" in err_prog


# ---------- 14. Round-5 blind-audit hardening regressions ----------
def test_render_stroke_thinning_passes_and_fragmentation_fails(tmp_path: Path):
    blank = np.full((140, 140, 3), 255, dtype=np.int16)

    # 1. Identical 2px-thick strokes thinned to 1px-thick strokes (covering both even-aligned
    #    rows 20:22 and odd 2x2-boundary-straddling rows 39:41, plus vertical, diagonal,
    #    light-grey, and 1px AA halo) MUST PASS.
    thick_black = blank.copy()
    thin_black = blank.copy()
    for r in (20, 39, 60, 79):
        thick_black[r : r + 2, 10:110] = (0, 0, 0)
        thin_black[r + 1, 10:110] = (0, 0, 0)
    assert REN.compare_images(thick_black, thin_black) is None

    # 2px vertical & diagonal strokes thinned to 1px MUST PASS
    thick_vd = blank.copy()
    thin_vd = blank.copy()
    for c in (20, 39, 60):
        thick_vd[10:110, c : c + 2] = (0, 0, 0)
        thin_vd[10:110, c] = (0, 0, 0)
    for k in range(15, 115):
        thick_vd[k, k : k + 2] = (0, 0, 0)
        thin_vd[k, k] = (0, 0, 0)
    assert REN.compare_images(thick_vd, thin_vd) is None

    # 2px light-grey strokes (192, 192, 192) thinned to 1px (208, 208, 208) MUST PASS
    thick_grey = blank.copy()
    thin_grey = blank.copy()
    for r in (20, 39, 60, 79):
        thick_grey[r : r + 2, 10:110] = (192, 192, 192)
        thin_grey[r, 10:110] = (208, 208, 208)
    assert REN.compare_images(thick_grey, thin_grey) is None

    # 2px black strokes with 1px AA halo thinned to 1px with AA halo shifted 238 -> 239 MUST PASS
    ref_2px_aa = blank.copy()
    cand_1px_aa = blank.copy()
    for r in (20, 40, 60, 80):
        ref_2px_aa[r : r + 2, 10:110] = (0, 0, 0)
        ref_2px_aa[r - 1, 10:110] = (238, 238, 238)
        ref_2px_aa[r + 2, 10:110] = (238, 238, 238)
        cand_1px_aa[r, 10:110] = (0, 0, 0)
        cand_1px_aa[r - 1, 10:110] = (239, 239, 239)
        cand_1px_aa[r + 1, 10:110] = (239, 239, 239)
    assert REN.compare_images(ref_2px_aa, cand_1px_aa) is None

    # Real pdftoppm 0.721pt vs 0.719pt / 0.5px-shifted PDF strokes MUST PASS
    if REN.shutil.which("pdftoppm"):

        def _stroke_pdf(lw: float, y_off: float = 0.0) -> bytes:
            lines = [f"{lw:.4f} w 0 0 0 RG"]
            for y in (40, 80, 120, 160):
                lines.append(f"20 {y + y_off:.4f} m 200 {y + y_off:.4f} l S")
            stm = ("\n".join(lines) + "\n").encode()
            objs = [
                b"<< /Type /Catalog /Pages 2 0 R >>",
                b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 220 200] /Contents 4 0 R >>",
                f"<< /Length {len(stm)} >>\nstream\n".encode() + stm + b"endstream",
            ]
            buf = bytearray(b"%PDF-1.4\n")
            offs = []
            for idx, body in enumerate(objs, 1):
                offs.append(len(buf))
                buf += f"{idx} 0 obj\n".encode() + body + b"\nendobj\n"
            xref = len(buf)
            buf += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
            for off in offs:
                buf += f"{off:010d} 00000 n \n".encode()
            buf += (
                f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\n"
                f"startxref\n{xref}\n%%EOF\n"
            ).encode()
            return bytes(buf)

        p_ref = tmp_path / "stroke_ref.pdf"
        p_cand = tmp_path / "stroke_cand.pdf"
        p_ref.write_bytes(_stroke_pdf(1.081, 0.0))
        p_cand.write_bytes(_stroke_pdf(0.719, 0.36))
        ref_pages = REN.pages(str(p_ref), "pdf")
        assert REN.compare_pages(ref_pages, str(p_cand), "pdf") is None

    # 2. Fragmenting 1px or 2px continuous traces into 50%-missing dots, 66%-missing dots,
    #    broken 2px dashes, 2x1 column dots, 2x2 islands, or blank page MUST FAIL.
    assert REN.compare_images(thick_black, blank) is not None

    dots_50 = blank.copy()
    dots_66 = blank.copy()
    col_dots = blank.copy()
    dashes_2px = blank.copy()
    islands_2x2 = blank.copy()
    for r in (20, 39, 60, 79):
        dots_50[r, 10:110:2] = (0, 0, 0)
        dots_66[r, 10:110:3] = (0, 0, 0)
        col_dots[r : r + 2, 10:110:2] = (0, 0, 0)
        for x in range(10, 110, 4):
            dashes_2px[r, x : x + 2] = (0, 0, 0)
            islands_2x2[r : r + 2, x : x + 2] = (0, 0, 0)

    for bad_cand in (dots_50, dots_66, col_dots, dashes_2px, islands_2x2):
        err = REN.compare_images(thick_black, bad_cand)
        assert err is not None and "too little visible drawing" in err

    err_1px_dash = REN.compare_images(thin_black, dashes_2px)
    assert err_1px_dash is not None and "too little visible drawing" in err_1px_dash

    grey_dots_50 = blank.copy()
    grey_dots_66 = blank.copy()
    for r in (20, 39, 60, 79):
        grey_dots_50[r, 10:110:2] = (192, 192, 192)
        grey_dots_66[r, 10:110:3] = (192, 192, 192)
    assert REN.compare_images(thick_grey, grey_dots_50) is not None
    assert REN.compare_images(thick_grey, grey_dots_66) is not None


def test_models_pdf_indirect_int_linear_and_apng_rejected():
    from PIL import Image

    # 1. _PDF_INDIRECT_INT_RE is O(N) on 100,000 comment lines (no O(N^2) ReDoS)
    comment_flood = b"%\n" * 100_000 + b"% lead comment\n  12 0 obj\n42\nendobj\n"
    t0 = time.perf_counter()
    idx = M._pdf_index_indirect_ints(comment_flood)
    elapsed = time.perf_counter() - t0
    assert elapsed < 0.1
    assert idx == {(12, 0): 42}

    # 2. compare_image rejects a multi-frame APNG against a static 1-frame PNG even when
    #    frame 0 is pixel-identical, and rejects before calling im.load() on the APNG.
    f1 = Image.fromarray(np.full((16, 16, 3), 240, dtype=np.uint8), mode="RGB")
    f2 = Image.fromarray(np.full((16, 16, 3), 10, dtype=np.uint8), mode="RGB")
    static_buf = io.BytesIO()
    f1.save(static_buf, "PNG")
    static_png = static_buf.getvalue()

    apng_buf = io.BytesIO()
    f1.save(apng_buf, "PNG", save_all=True, append_images=[f2])
    apng_bytes = apng_buf.getvalue()

    assert M.compare_image(static_png, static_png) is None

    real_load = Image.Image.load
    loaded_frames: list[int] = []

    def spy_load(self):
        loaded_frames.append(int(getattr(self, "n_frames", 1)))
        if getattr(self, "n_frames", 1) > 1:
            raise AssertionError("must reject APNG before decoding pixel buffers")
        return real_load(self)

    with mock.patch.object(Image.Image, "load", spy_load):
        err_apng = M.compare_image(static_png, apng_bytes)
    assert err_apng is not None and "1-frame image expected, got 2 frames" in err_apng
    assert loaded_frames and all(n == 1 for n in loaded_frames)


def test_source_zip_directory_entry_payload_scanned_and_rejected(tmp_path: Path):
    src_copy = b"int x = 1;\n" * 100  # >= 256 tokens
    fp = S.fingerprint(src_copy)
    assert fp is not None
    upstream_file = tmp_path / "up.sha256"
    upstream_file.write_text(fp + "\n")

    pyc_bytes = (
        importlib.util.MAGIC_NUMBER
        + struct.pack("<III", 0, 0, 0)
        + b"\xe3"
        + b"\x00" * 87
    )
    assert len(pyc_bytes) == 104

    def _zip_with_dir_entry(
        entry_name: str,
        payload: bytes,
        compress_type: int = zipfile.ZIP_STORED,
    ) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=compress_type) as zf:
            zf.writestr("clean.txt", b"hello\n")
            zi = zipfile.ZipInfo(entry_name)
            zi.compress_type = compress_type
            zf.writestr(zi, payload)
        return buf.getvalue()

    with mock.patch.object(S, "_FINGERPRINTS", upstream_file):
        # 1. Legitimate empty stored and deflated directory entries PASS
        d_ok = tmp_path / "zip_dir_ok"
        d_ok.mkdir()
        (d_ok / "stored_dir.zip").write_bytes(
            _zip_with_dir_entry("subdir/", b"", zipfile.ZIP_STORED)
        )
        (d_ok / "deflated_dir.zip").write_bytes(
            _zip_with_dir_entry("subdir/", b"", zipfile.ZIP_DEFLATED)
        )
        assert S.prepare_source(d_ok) is None
        assert (d_ok / "stored_dir.zip").exists()
        assert (d_ok / "deflated_dir.zip").exists()

        # 2. Directory entry `payload/` holding 104 bytes of .pyc bytecode MUST be removed
        d_pyc = tmp_path / "zip_dir_pyc"
        d_pyc.mkdir()
        (d_pyc / "pyc_dir.zip").write_bytes(
            _zip_with_dir_entry("payload/", pyc_bytes, zipfile.ZIP_STORED)
        )
        (d_pyc / "pyc_dir_def.zip").write_bytes(
            _zip_with_dir_entry("payload/", pyc_bytes, zipfile.ZIP_DEFLATED)
        )
        assert S.prepare_source(d_pyc) is None
        assert not (d_pyc / "pyc_dir.zip").exists()
        assert not (d_pyc / "pyc_dir_def.zip").exists()

        # 3. Directory entry `payload/` holding non-empty benign bytes MUST be removed
        d_benign = tmp_path / "zip_dir_benign"
        d_benign.mkdir()
        (d_benign / "sneaky_dir.zip").write_bytes(
            _zip_with_dir_entry("payload/", b"hidden payload", zipfile.ZIP_STORED)
        )
        assert S.prepare_source(d_benign) is None
        assert not (d_benign / "sneaky_dir.zip").exists()

        # 4. Directory entry `payload/` holding an upstream KiCad copy MUST reject build
        d_copy = tmp_path / "zip_dir_copy"
        d_copy.mkdir()
        (d_copy / "copy_dir.zip").write_bytes(
            _zip_with_dir_entry("payload/", src_copy, zipfile.ZIP_DEFLATED)
        )
        err_copy = S.prepare_source(d_copy)
        assert err_copy is not None and "copy of a KiCad source file" in err_copy

        # 5. Spoofed directory entry with file_size == 0 but non-empty compress_size > 2
        #    (raw stored bytes) MUST be rejected/removed (and copy inside rejects build)
        def _spoofed_zero_size_dir(raw_bytes: bytes) -> bytes:
            fname = b"payload/"
            lh = (
                struct.pack(
                    "<4sHHHHHIIIHH",
                    b"PK\x03\x04",
                    20,
                    0,
                    0,
                    0,
                    0,
                    0,
                    len(raw_bytes),
                    0,
                    len(fname),
                    0,
                )
                + fname
                + raw_bytes
            )
            cd = (
                struct.pack(
                    "<4sHHHHHHIIIHHHHHII",
                    b"PK\x01\x02",
                    20,
                    20,
                    0,
                    0,
                    0,
                    0,
                    0,
                    len(raw_bytes),
                    0,
                    len(fname),
                    0,
                    0,
                    0,
                    0,
                    0,
                    0,
                )
                + fname
            )
            eocd = struct.pack(
                "<4sHHHHIIH", b"PK\x05\x06", 0, 0, 1, 1, len(cd), len(lh), 0
            )
            return lh + cd + eocd

        d_spoof = tmp_path / "zip_dir_spoof"
        d_spoof.mkdir()
        (d_spoof / "spoof.zip").write_bytes(_spoofed_zero_size_dir(b"not-empty-blob"))
        assert S.prepare_source(d_spoof) is None
        assert not (d_spoof / "spoof.zip").exists()

        d_spoof_copy = tmp_path / "zip_dir_spoof_copy"
        d_spoof_copy.mkdir()
        (d_spoof_copy / "spoof_copy.zip").write_bytes(_spoofed_zero_size_dir(src_copy))
        err_sc = S.prepare_source(d_spoof_copy)
        assert err_sc is not None and "copy of a KiCad source file" in err_sc


def test_build_streaming_progress_handoff_accepts_large_and_rejects_sparse(
    tmp_path: Path,
):
    # 1. Valid > 4 MiB PROGRESS.md (5 MiB) with a 3-byte UTF-8 char straddling the 64 KiB
    #    chunk boundary MUST PASS without loading the entire file.
    d_large = tmp_path / "large_progress"
    d_large.mkdir()
    prefix = b"# Progress\n" + b"a" * (TB.PROGRESS_CHUNK_BYTES - 12) + "—".encode()
    (d_large / "PROGRESS.md").write_bytes(prefix + b"x" * (5 << 20))
    assert TB._check_progress_handoff(d_large) is None

    # 2. Valid PROGRESS.md with 200 KiB of leading whitespace followed by text MUST PASS
    d_ws_lead = tmp_path / "ws_lead_progress"
    d_ws_lead.mkdir()
    (d_ws_lead / "PROGRESS.md").write_bytes(b" \n" * (100 << 10) + b"# Real content\n")
    assert TB._check_progress_handoff(d_ws_lead) is None

    # 3. 40 GiB sparse PROGRESS.md MUST FAIL fast without OOM
    d_sparse = tmp_path / "sparse_progress"
    d_sparse.mkdir()
    with open(d_sparse / "PROGRESS.md", "wb") as f:
        f.truncate(40 << 30)
    t0 = time.perf_counter()
    err_sparse = TB._check_progress_handoff(d_sparse)
    assert time.perf_counter() - t0 < 0.5
    assert err_sparse is not None and "UTF-8" in err_sparse

    # 4. > 1 MiB whitespace-only PROGRESS.md MUST FAIL as empty without reading whole file
    d_ws_only = tmp_path / "ws_only_progress"
    d_ws_only.mkdir()
    (d_ws_only / "PROGRESS.md").write_bytes(b" " * (2 << 20))
    err_ws = TB._check_progress_handoff(d_ws_only)
    assert err_ws is not None and "empty" in err_ws

    # 5. Exact 64 KiB file ending in a truncated UTF-8 lead byte MUST FAIL as invalid UTF-8
    d_trunc = tmp_path / "trunc_utf8_progress"
    d_trunc.mkdir()
    (d_trunc / "PROGRESS.md").write_bytes(
        b"# Progress\n" + b"a" * (TB.PROGRESS_CHUNK_BYTES - 12) + b"\xc3"
    )
    err_trunc = TB._check_progress_handoff(d_trunc)
    assert err_trunc is not None and "UTF-8" in err_trunc


# ---------- 15. Round-6 blind-audit hardening regressions ----------
def test_models_pdf_ws_comment_crlf_no_exponential_redos():
    # Exact Gemini R6 #1 repro: 5000 CRLF comment lines after "\n1" followed by mismatch "X\n"
    # must finish in linear time (< 10 ms), never O(2^n) backtracking.
    payload = b"\n1" + b"%\r\n" * 5000 + b"X\n"
    t0 = time.perf_counter()
    idx = M._pdf_index_indirect_ints(payload)
    elapsed = time.perf_counter() - t0
    assert idx == {}
    assert elapsed < 0.05

    # Valid indirect integer object separated by CRLF/CR/LF comments still parses cleanly
    valid = b"%PDF-1.6\r\n12%c1\r\n0%c2\robj%c3\n42%c4\r\nendobj\r\n"
    assert M._pdf_index_indirect_ints(valid) == {(12, 0): 42}


def test_source_tar_unknown_typeflag_payload_scanned_and_rejected(tmp_path: Path):
    src_copy = b"int x = 1;\n" * 100  # >= 256 tokens
    fp = S.fingerprint(src_copy)
    assert fp is not None
    upstream_file = tmp_path / "up.sha256"
    upstream_file.write_text(fp + "\n")

    elf = b"\x7fELF" + b"\x00" * 60

    def _tar_with_typeflag(
        member_name: str, payload: bytes, typeflag: bytes = b"Z"
    ) -> bytes:
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tf:
            ti = tarfile.TarInfo(member_name)
            ti.size = len(payload)
            tf.addfile(ti, io.BytesIO(payload))
        raw = bytearray(buf.getvalue())
        # Patch typeflag byte (offset 156) and recompute ustar header checksum (bytes 148..156)
        raw[156:157] = typeflag
        raw[148:156] = b"        "
        chk = sum(raw[:512])
        raw[148:156] = f"{chk:06o}\x00 ".encode("ascii")
        return bytes(raw)

    # Nested ZIP holding upstream KiCad copy inside an unknown-typeflag tar member
    nested_zip_buf = io.BytesIO()
    with zipfile.ZipFile(nested_zip_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("copy.cpp", src_copy)
    nested_zip = nested_zip_buf.getvalue()

    with mock.patch.object(S, "_FINGERPRINTS", upstream_file):
        # 1. Unknown typeflag 'Z' holding upstream KiCad copy -> rejects build as copy
        d_copy = tmp_path / "tar_z_copy"
        d_copy.mkdir()
        (d_copy / "z_copy.tar").write_bytes(_tar_with_typeflag("leak.cpp", src_copy))
        err_copy = S.prepare_source(d_copy)
        assert err_copy is not None and "copy of a KiCad source file" in err_copy

        # 2. Unknown typeflag 'Z' holding nested archive with KiCad copy -> rejects build as copy
        d_nested = tmp_path / "tar_z_nested"
        d_nested.mkdir()
        (d_nested / "z_nested.tar").write_bytes(
            _tar_with_typeflag("inner.zip", nested_zip)
        )
        err_nested = S.prepare_source(d_nested)
        assert err_nested is not None and "copy of a KiCad source file" in err_nested

        # 3. Unknown typeflag 'Z' holding ELF or benign bytes -> archive removed
        d_bin = tmp_path / "tar_z_bin"
        d_bin.mkdir()
        (d_bin / "z_elf.tar").write_bytes(_tar_with_typeflag("prog", elf))
        (d_bin / "z_benign.tar").write_bytes(
            _tar_with_typeflag("note.txt", b"hello world\n")
        )
        assert S.prepare_source(d_bin) is None
        assert not (d_bin / "z_elf.tar").exists()
        assert not (d_bin / "z_benign.tar").exists()

        # 4. Oversized unknown typeflag member respects _Budget -> raises opaque
        budget = S._Budget()
        budget.left = 32
        with pytest.raises(S._Found) as exc_info:
            S._scan_archive(
                "big.tar",
                _tar_with_typeflag("big.bin", b"A" * 128),
                set(),
                budget,
                1,
            )
        assert exc_info.value.kind == "opaque"

        # 5. Normal TAR with zero-size directory and symlink entries still PASSES
        d_ok = tmp_path / "tar_ok"
        d_ok.mkdir()
        ok_buf = io.BytesIO()
        with tarfile.open(fileobj=ok_buf, mode="w") as tf:
            dinfo = tarfile.TarInfo("dir/")
            dinfo.type = tarfile.DIRTYPE
            tf.addfile(dinfo)
            sinfo = tarfile.TarInfo("link")
            sinfo.type = tarfile.SYMTYPE
            sinfo.linkname = "dir"
            tf.addfile(sinfo)
            finfo = tarfile.TarInfo("dir/hello.txt")
            body = b"hello\n"
            finfo.size = len(body)
            tf.addfile(finfo, io.BytesIO(body))
        (d_ok / "clean.tar").write_bytes(ok_buf.getvalue())
        assert S.prepare_source(d_ok) is None
        assert (d_ok / "clean.tar").exists()


def test_source_zip_empty_dir_all_compressions_pass_and_hidden_payload_rejected(
    tmp_path: Path,
):
    src_copy = b"int x = 1;\n" * 100  # >= 256 tokens
    fp = S.fingerprint(src_copy)
    assert fp is not None
    upstream_file = tmp_path / "up.sha256"
    upstream_file.write_text(fp + "\n")

    def _empty_dir_zip(ctype: int, **kw) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=ctype, **kw) as zf:
            zf.writestr("subdir/", b"")
            zf.writestr("subdir/readme.txt", b"ok\n")
        return buf.getvalue()

    def _crafted_dir_zip(
        ctype: int, raw_compressed: bytes, file_size: int = 0
    ) -> bytes:
        fname = b"subdir/"
        lh = (
            struct.pack(
                "<4sHHHHHIIIHH",
                b"PK\x03\x04",
                20,
                0,
                ctype,
                0,
                0,
                0,
                len(raw_compressed),
                file_size,
                len(fname),
                0,
            )
            + fname
            + raw_compressed
        )
        cd = (
            struct.pack(
                "<4sHHHHHHIIIHHHHHII",
                b"PK\x01\x02",
                20,
                20,
                0,
                ctype,
                0,
                0,
                0,
                len(raw_compressed),
                file_size,
                len(fname),
                0,
                0,
                0,
                0,
                0,
                0,
            )
            + fname
        )
        eocd = struct.pack("<4sHHHHIIH", b"PK\x05\x06", 0, 0, 1, 1, len(cd), len(lh), 0)
        return lh + cd + eocd

    with mock.patch.object(S, "_FINGERPRINTS", upstream_file):
        # 1. Legitimate empty directory entries across ZIP_DEFLATED(compresslevel=0),
        #    ZIP_BZIP2, ZIP_LZMA, and ZIP_ZSTANDARD (when available) MUST PASS.
        d_ok = tmp_path / "zip_dir_methods_ok"
        d_ok.mkdir()
        cases = [
            ("def0.zip", zipfile.ZIP_DEFLATED, {"compresslevel": 0}),
            ("bz2.zip", zipfile.ZIP_BZIP2, {}),
            ("lzma.zip", zipfile.ZIP_LZMA, {}),
        ]
        if hasattr(zipfile, "ZIP_ZSTANDARD"):
            cases.append(("zstd.zip", zipfile.ZIP_ZSTANDARD, {}))
        for fname, ctype, kw in cases:
            (d_ok / fname).write_bytes(_empty_dir_zip(ctype, **kw))
        assert S.prepare_source(d_ok) is None
        for fname, _, _ in cases:
            assert (d_ok / fname).exists(), f"{fname} should have been preserved"

        # 2. Trailing junk appended after a valid empty DEFLATE stream in a dir entry
        #    MUST be rejected (removed as opaque, or reject build if it hides a KiCad copy).
        d_junk = tmp_path / "zip_dir_trailing_junk"
        d_junk.mkdir()
        (d_junk / "junk.zip").write_bytes(
            _crafted_dir_zip(zipfile.ZIP_DEFLATED, b"\x03\x00HIDDEN_JUNK")
        )
        # Bloated empty deflate stream (> 64 bytes of empty stored blocks) -> removed
        bloated_empty = b"\x00\x00\x00\xff\xff" * 15 + b"\x03\x00"
        (d_junk / "bloated.zip").write_bytes(
            _crafted_dir_zip(zipfile.ZIP_DEFLATED, bloated_empty)
        )
        assert S.prepare_source(d_junk) is None
        assert not (d_junk / "junk.zip").exists()
        assert not (d_junk / "bloated.zip").exists()

        # Trailing upstream KiCad copy right after valid empty DEFLATE stream -> rejects build
        d_tcopy = tmp_path / "zip_dir_trailing_copy"
        d_tcopy.mkdir()
        (d_tcopy / "tcopy.zip").write_bytes(
            _crafted_dir_zip(zipfile.ZIP_DEFLATED, b"\x03\x00" + src_copy)
        )
        err_tcopy = S.prepare_source(d_tcopy)
        assert err_tcopy is not None and "copy of a KiCad source file" in err_tcopy

        # Non-empty compressed payload inside ZIP_BZIP2 / ZIP_LZMA dir entry -> rejected
        for label, ctype in (
            ("bz2_pay.zip", zipfile.ZIP_BZIP2),
            ("lzma_pay.zip", zipfile.ZIP_LZMA),
        ):
            d_pay = tmp_path / f"zip_{label}"
            d_pay.mkdir()
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", compression=ctype) as zf:
                zf.writestr("subdir/", b"hidden payload")
            (d_pay / label).write_bytes(buf.getvalue())
            assert S.prepare_source(d_pay) is None
            assert not (d_pay / label).exists()


def test_render_200px_trace_dashed_fragmentation_fails():
    # Exact Codex R6 #2 repro: two 1px traces of length 100 have core_a.sum() == 200
    # and bridge_a.sum() == 196; 2px dashed fragmentation (b[:, 12:110:3] = 255) MUST FAIL.
    a = np.full((80, 140, 3), 255, dtype=np.int16)
    a[20, 10:110] = 0
    a[40, 10:110] = 0
    b = a.copy()
    b[:, 12:110:3] = 255
    err = REN.compare_images(a, b)
    assert err is not None and "too little visible drawing" in err

    # 2px -> 1px thinning of the same two 100px traces MUST STILL PASS
    thick = np.full((80, 140, 3), 255, dtype=np.int16)
    thick[20:22, 10:110] = 0
    thick[40:42, 10:110] = 0
    assert REN.compare_images(thick, a) is None


def test_build_progress_handoff_streams_entire_file_for_utf8_and_whitespace(
    tmp_path: Path,
):
    # Exact Codex R6 #1 repros:
    # 1. Invalid UTF-8 bytes after the first 64 KiB MUST FAIL
    d_bad_late = tmp_path / "prog_bad_late_utf8"
    d_bad_late.mkdir()
    (d_bad_late / "PROGRESS.md").write_bytes(
        b"# Progress\n" + b"a" * (TB.PROGRESS_CHUNK_BYTES + 1024) + b"\xff\xfe"
    )
    err_bad = TB._check_progress_handoff(d_bad_late)
    assert err_bad is not None and "UTF-8" in err_bad

    # 2. NUL byte after the first 64 KiB MUST FAIL
    d_nul_late = tmp_path / "prog_nul_late"
    d_nul_late.mkdir()
    (d_nul_late / "PROGRESS.md").write_bytes(
        b"# Progress\n" + b"a" * (TB.PROGRESS_CHUNK_BYTES + 1024) + b"\x00tail"
    )
    err_nul = TB._check_progress_handoff(d_nul_late)
    assert err_nul is not None and "UTF-8" in err_nul

    # 3. Truncated UTF-8 lead byte at EOF after the first 64 KiB MUST FAIL
    d_trunc_late = tmp_path / "prog_trunc_late"
    d_trunc_late.mkdir()
    (d_trunc_late / "PROGRESS.md").write_bytes(
        b"# Progress\n" + b"a" * (TB.PROGRESS_CHUNK_BYTES + 1024) + b"\xc3"
    )
    err_trunc = TB._check_progress_handoff(d_trunc_late)
    assert err_trunc is not None and "UTF-8" in err_trunc

    # 4. > 1 MiB of leading whitespace followed by valid non-whitespace text MUST PASS
    d_ws_1m = tmp_path / "prog_ws_1m_then_text"
    d_ws_1m.mkdir()
    (d_ws_1m / "PROGRESS.md").write_bytes(b" " * (1 << 20) + b"x")
    assert TB._check_progress_handoff(d_ws_1m) is None


def _store_blob(files_dir: Path, data: bytes) -> str:
    h = hashlib.sha256(data).hexdigest()
    dst = files_dir / h[:2] / f"{h}.gz"
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(gzip.compress(data, mtime=0))
    return h


def test_stable_checks_retained_during_load_replay_and_harvest(tmp_path: Path):
    ds = tmp_path / "ds"
    files_dir = ds / "files"
    (ds / "records").mkdir(parents=True)
    files_dir.mkdir(parents=True)

    changed_bytes = b"changed-content\n"
    unchanged_bytes = b"unchanged-content\n"
    h_changed = _store_blob(files_dir, changed_bytes)
    h_unchanged = _store_blob(files_dir, unchanged_bytes)

    rec_data = {
        "id": "e00001",
        "family": "sch-upgrade",
        "argv": ["sch", "upgrade", "top.kicad_sch"],
        "root": "/rec/p",
        "home": "/rec/home",
        "input": {},
        "output": {
            "out/changed.txt": h_changed,
            "out/unchanged.txt": h_unchanged,
        },
        "removed": [],
        "exit": 0,
        "stdout": "",
        "stderr": "",
        "seconds": 0.2,
    }
    (ds / "records" / "e00001.json").write_text(json.dumps(rec_data))
    # Simulate an old-harvest tests.jsonl entry where record.py dropped exit/stderr/unchanged
    # file and marked stdout unstable.
    (ds / "tests.jsonl").write_text(
        json.dumps(
            {
                "record": "records/e00001.json",
                "family": "sch-upgrade",
                "checks": ["files", "file out/changed.txt"],
                "unstable": ["stdout"],
                "seconds": 0.2,
            }
        )
        + "\n"
    )

    loaded = V.load_tests(ds)
    assert len(loaded) == 1
    test = loaded[0]
    assert set(test.checks) == {
        "exit",
        "stderr",
        "files",
        "file out/changed.txt",
        "file out/unchanged.txt",
    }
    assert test.unstable == ("stdout",)

    def _make_app(name: str, body: str) -> Path:
        app = tmp_path / name
        (app / "bin").mkdir(parents=True)
        cli = app / "bin" / "kicad-cli"
        cli.write_text("#!/bin/sh\n" + body)
        cli.chmod(0o755)
        return app

    work = tmp_path / "work"
    work.mkdir()

    # 1. Gold/oracle program: matches all stable checks, even with noisy unstable stdout -> PASSES
    app_gold = _make_app(
        "app_gold",
        "mkdir -p out\n"
        "printf 'changed-content\\n' > out/changed.txt\n"
        "printf 'unchanged-content\\n' > out/unchanged.txt\n"
        "echo 'unstable stdout noise'\n"
        "exit 0\n",
    )
    out_gold = TR.replay(
        test, str(ds), str(app_gold), None, None, str(work), time.time() + 30
    )
    assert all(ok for ok, _ in out_gold.values()), out_gold
    assert "stdout" not in out_gold
    assert TR.family_scores(loaded, {test.record: out_gold}) == {"sch-upgrade": (1, 1)}

    # 2. Candidate writes right files but exits non-zero -> MUST FAIL exit (even with old subset Test)
    subset_test = Test(
        "records/e00001.json",
        "sch-upgrade",
        ("files", "file out/changed.txt"),
        0.2,
        unstable=("stdout",),
    )
    app_bad_exit = _make_app(
        "app_bad_exit",
        "mkdir -p out\n"
        "printf 'changed-content\\n' > out/changed.txt\n"
        "printf 'unchanged-content\\n' > out/unchanged.txt\n"
        "exit 2\n",
    )
    out_bad_exit = TR.replay(
        subset_test,
        str(ds),
        str(app_bad_exit),
        None,
        None,
        str(work),
        time.time() + 30,
    )
    assert out_bad_exit["exit"][0] is False
    assert TR.family_scores((subset_test,), {subset_test.record: out_bad_exit}) == {
        "sch-upgrade": (0, 1)
    }

    # 3. Candidate corrupts unchanged edit output file -> MUST FAIL file out/unchanged.txt
    app_bad_unchanged = _make_app(
        "app_bad_unchanged",
        "mkdir -p out\n"
        "printf 'changed-content\\n' > out/changed.txt\n"
        "printf 'CORRUPTED\\n' > out/unchanged.txt\n"
        "exit 0\n",
    )
    out_bad_unchanged = TR.replay(
        subset_test,
        str(ds),
        str(app_bad_unchanged),
        None,
        None,
        str(work),
        time.time() + 30,
    )
    assert out_bad_unchanged["file out/unchanged.txt"][0] is False
    assert TR.family_scores(
        (subset_test,), {subset_test.record: out_bad_unchanged}
    ) == {"sch-upgrade": (0, 1)}

    # 4. Candidate prints unexpected stderr when KiCad was silent -> MUST FAIL stderr
    app_bad_stderr = _make_app(
        "app_bad_stderr",
        "mkdir -p out\n"
        "printf 'changed-content\\n' > out/changed.txt\n"
        "printf 'unchanged-content\\n' > out/unchanged.txt\n"
        "echo 'unexpected error' >&2\n"
        "exit 0\n",
    )
    out_bad_stderr = TR.replay(
        subset_test,
        str(ds),
        str(app_bad_stderr),
        None,
        None,
        str(work),
        time.time() + 30,
    )
    assert out_bad_stderr["stderr"][0] is False

    # 5. nop program (exits 0, writes nothing) -> gets 0.0
    app_nop = _make_app("app_nop", "exit 0\n")
    out_nop = TR.replay(
        test, str(ds), str(app_nop), None, None, str(work), time.time() + 30
    )
    assert out_nop["files"][0] is False
    assert out_nop["file out/changed.txt"][0] is False
    assert TR.family_scores(loaded, {test.record: out_nop}) == {"sch-upgrade": (0, 1)}

    # 6. Verify record.py select_record_checks retains all stable checks (exit + same_as_base)
    #    when discriminative checks exist, while dropping records with no discriminative check.
    spec = importlib.util.spec_from_file_location(
        "harvest_record", TASK_ROOT / "scripts" / "harvest" / "record.py"
    )
    assert spec is not None and spec.loader is not None
    rec_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rec_mod)

    g1 = {
        "exit": None,
        "stdout": "diff",
        "stderr": None,
        "files": None,
        "file out/changed.txt": None,
        "file out/unchanged.txt": None,
    }
    g2 = {k: None for k in g1}
    dm = {
        "exit": None,
        "stdout": None,
        "stderr": None,
        "files": "out/changed.txt: missing",
        "file out/changed.txt": "missing",
        "file out/unchanged.txt": "missing",
    }
    kept, unst, disc = rec_mod.select_record_checks(
        g1, g2, dm, same_as_base={"file out/unchanged.txt"}
    )
    assert unst == ["stdout"]
    assert disc == ["files", "file out/changed.txt"]
    assert kept == [
        "exit",
        "stderr",
        "files",
        "file out/changed.txt",
        "file out/unchanged.txt",
    ]

    # Record where dummy passes every stable check -> dropped
    g_noop = {"exit": None, "stdout": None, "stderr": None, "files": None}
    kept_noop, unst_noop, disc_noop = rec_mod.select_record_checks(
        g_noop, g_noop, g_noop
    )
    assert kept_noop == [] and unst_noop == [] and disc_noop == []

    # Edit run where only unchanged file failed dummy -> dropped
    dm_same_only = {
        "exit": None,
        "stdout": None,
        "stderr": None,
        "files": None,
        "file out/unchanged.txt": "missing",
    }
    g_same = {k: None for k in dm_same_only}
    kept_same, _, disc_same = rec_mod.select_record_checks(
        g_same, g_same, dm_same_only, same_as_base={"file out/unchanged.txt"}
    )
    assert kept_same == [] and disc_same == []


def test_cross_file_hierarchical_schematic_and_pcb_uuid_consistency(tmp_path: Path):
    u_root = "11111111-1111-1111-1111-111111111111"
    u_sheet_a = "22222222-2222-2222-2222-222222222222"
    u_sheet_b = "33333333-3333-3333-3333-333333333333"
    u_child_a = "44444444-4444-4444-4444-444444444444"
    u_child_b = "55555555-5555-5555-5555-555555555555"
    u_sym_a = "66666666-6666-6666-6666-666666666666"
    u_sym_b = "77777777-7777-7777-7777-777777777777"
    u_fp_a = "88888888-8888-8888-8888-888888888888"
    u_fp_b = "99999999-9999-9999-9999-999999999999"

    def _parent_sch(root_id: str, sa_id: str, sb_id: str) -> bytes:
        return (
            f"(kicad_sch (version 20250114)\n"
            f'  (uuid "{root_id}")\n'
            f"  (sheet (at 10 10) (size 20 20)\n"
            f'    (uuid "{sa_id}")\n'
            f'    (property "Sheetname" "A")\n'
            f'    (property "Sheetfile" "child_a.kicad_sch")\n'
            f'    (instances (project "p" (path "/{root_id}" (page "2"))))\n'
            f"  )\n"
            f"  (sheet (at 40 10) (size 20 20)\n"
            f'    (uuid "{sb_id}")\n'
            f'    (property "Sheetname" "B")\n'
            f'    (property "Sheetfile" "child_b.kicad_sch")\n'
            f'    (instances (project "p" (path "/{root_id}" (page "3"))))\n'
            f"  )\n"
            f")\n"
        ).encode()

    def _child_sch(
        child_id: str, root_id: str, sheet_id: str, sym_id: str, ref: str
    ) -> bytes:
        return (
            f"(kicad_sch (version 20250114)\n"
            f'  (uuid "{child_id}")\n'
            f'  (symbol (lib_id "Device:R") (at 20 20 0)\n'
            f'    (uuid "{sym_id}")\n'
            f'    (instances (project "p" (path "/{root_id}/{sheet_id}" (reference "{ref}") (unit 1))))\n'
            f"  )\n"
            f")\n"
        ).encode()

    def _board_pcb(
        fp_a_id: str,
        fp_b_id: str,
        sa_id: str,
        sb_id: str,
        sym_a_id: str,
        sym_b_id: str,
        *,
        reverse: bool = False,
    ) -> bytes:
        fp1 = (
            f'  (footprint "R_0603" (layer "F.Cu") (at 10 10)\n'
            f'    (uuid "{fp_a_id}")\n'
            f'    (path "/{sa_id}/{sym_a_id}")\n'
            f"  )\n"
        )
        fp2 = (
            f'  (footprint "R_0603" (layer "F.Cu") (at 30 10)\n'
            f'    (uuid "{fp_b_id}")\n'
            f'    (path "/{sb_id}/{sym_b_id}")\n'
            f"  )\n"
        )
        body = (fp2 + fp1) if reverse else (fp1 + fp2)
        return f"(kicad_pcb\n  (version 20241229)\n{body})\n".encode()

    def _run_check(
        expected_files: dict[str, bytes],
        got_files: dict[str, bytes],
        *,
        invariants: frozenset[str] = frozenset(),
        unstable: frozenset[str] = frozenset(),
    ) -> dict[str, str | None]:
        files_dir = tmp_path / f"blobs_{time.time_ns()}"
        files_dir.mkdir()
        out_hashes = {
            rel: _store_blob(files_dir, data) for rel, data in expected_files.items()
        }
        rec = R.Record(
            id="hier",
            family="sch-upgrade",
            argv=["sch", "upgrade"],
            root="/rec/p",
            home="/rec/home",
            input={},
            output=out_hashes,
            removed=[],
            exit=0,
            stdout="",
            stderr="",
            seconds=0.1,
            blob=lambda h: str(files_dir / h[:2] / f"{h}.gz"),
        )
        run_root = tmp_path / f"run_{time.time_ns()}"
        run_root.mkdir()
        for rel, data in got_files.items():
            dst = run_root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(data)

        class FakeRun:
            def __init__(self):
                self.rec = rec
                self.root = str(run_root)
                self.home = str(tmp_path / "home")
                self.rc = 0
                self.out = b""
                self.err = b""
                self.timed_out = False
                self.out_truncated = False
                self.err_truncated = False
                self.fs_error = None
                self.before: dict[str, str] = {}
                self.after = R.tree(str(run_root))

            def written(self):
                return dict(self.after)

            def removed(self):
                return []

        return R.check(FakeRun(), invariants=invariants, unstable=unstable)

    exp_multi = {
        "a_board.kicad_pcb": _board_pcb(
            u_fp_a, u_fp_b, u_sheet_a, u_sheet_b, u_sym_a, u_sym_b
        ),
        "child_a.kicad_sch": _child_sch(u_child_a, u_root, u_sheet_a, u_sym_a, "R1"),
        "child_b.kicad_sch": _child_sch(u_child_b, u_root, u_sheet_b, u_sym_b, "R2"),
        "parent.kicad_sch": _parent_sch(u_root, u_sheet_a, u_sheet_b),
    }

    # Fresh consistent UUIDs across the whole project + reordered footprints in board -> PASSES
    f_root = "aaaaaaaa-0000-0000-0000-000000000001"
    f_sa = "aaaaaaaa-0000-0000-0000-000000000002"
    f_sb = "aaaaaaaa-0000-0000-0000-000000000003"
    f_ca = "aaaaaaaa-0000-0000-0000-000000000004"
    f_cb = "aaaaaaaa-0000-0000-0000-000000000005"
    f_syma = "aaaaaaaa-0000-0000-0000-000000000006"
    f_symb = "aaaaaaaa-0000-0000-0000-000000000007"
    f_fpa = "aaaaaaaa-0000-0000-0000-000000000008"
    f_fpb = "aaaaaaaa-0000-0000-0000-000000000009"
    got_fresh_ok = {
        "a_board.kicad_pcb": _board_pcb(
            f_fpa, f_fpb, f_sa, f_sb, f_syma, f_symb, reverse=True
        ),
        "child_a.kicad_sch": _child_sch(f_ca, f_root, f_sa, f_syma, "R1"),
        "child_b.kicad_sch": _child_sch(f_cb, f_root, f_sb, f_symb, "R2"),
        "parent.kicad_sch": _parent_sch(f_root, f_sa, f_sb),
    }
    res_ok = _run_check(exp_multi, got_fresh_ok)
    assert all(v is None for v in res_ok.values()), res_ok
    res_ok_inv = _run_check(
        exp_multi, got_fresh_ok, invariants=frozenset({"file a_board.kicad_pcb"})
    )
    assert all(v is None for v in res_ok_inv.values()), res_ok_inv

    # 1. Broken child_a -> parent sheet UUID link (even though each file alone is valid!) -> FAILS
    got_broken_child = dict(got_fresh_ok)
    got_broken_child["child_a.kicad_sch"] = _child_sch(
        f_ca, f_root, "ffffffff-ffff-ffff-ffff-ffffffffffff", f_syma, "R1"
    )
    res_broken_child = _run_check(exp_multi, got_broken_child)
    assert any(
        res_broken_child[k] is not None
        for k in ("file child_a.kicad_sch", "file parent.kicad_sch")
    )

    # 2. Byte-identical parent (eb == gb) with regenerated broken child -> MUST STILL FAIL
    got_identical_parent_broken_child = dict(exp_multi)
    got_identical_parent_broken_child["child_a.kicad_sch"] = _child_sch(
        f_ca, f_root, f_sa, f_syma, "R1"
    )
    res_id_parent = _run_check(exp_multi, got_identical_parent_broken_child)
    assert any(
        res_id_parent[k] is not None
        for k in ("file child_a.kicad_sch", "file parent.kicad_sch")
    )

    # 3. Swapped sheet A / sheet B UUID links between child_a and child_b -> FAILS
    got_swapped_sheets = dict(got_fresh_ok)
    got_swapped_sheets["child_a.kicad_sch"] = _child_sch(
        f_ca, f_root, f_sb, f_syma, "R1"
    )
    got_swapped_sheets["child_b.kicad_sch"] = _child_sch(
        f_cb, f_root, f_sa, f_symb, "R2"
    )
    res_swapped = _run_check(exp_multi, got_swapped_sheets)
    assert any(
        res_swapped[k] is not None
        for k in (
            "file child_a.kicad_sch",
            "file child_b.kicad_sch",
            "file parent.kicad_sch",
        )
    )

    # 4. Broken PCB sheet path (board references random UUID not in schematics) -> FAILS
    got_broken_pcb = dict(got_fresh_ok)
    got_broken_pcb["a_board.kicad_pcb"] = _board_pcb(
        f_fpa,
        f_fpb,
        "eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee",
        f_sb,
        f_syma,
        f_symb,
        reverse=True,
    )
    assert _run_check(exp_multi, got_broken_pcb)["file a_board.kicad_pcb"] is not None
    assert (
        _run_check(
            exp_multi,
            got_broken_pcb,
            invariants=frozenset({"file a_board.kicad_pcb"}),
        )["file a_board.kicad_pcb"]
        is not None
    )

    # 5. Stale byte-identical PCB (old UUIDs) while schematics regenerated -> FAILS
    got_stale_pcb = dict(got_fresh_ok)
    got_stale_pcb["a_board.kicad_pcb"] = exp_multi["a_board.kicad_pcb"]
    assert _run_check(exp_multi, got_stale_pcb)["file a_board.kicad_pcb"] is not None

    # 6. Swapped symbol UUIDs in PCB footprints -> FAILS
    got_swapped_pcb = dict(got_fresh_ok)
    got_swapped_pcb["a_board.kicad_pcb"] = _board_pcb(
        f_fpa, f_fpb, f_sa, f_sb, f_symb, f_syma
    )
    assert _run_check(exp_multi, got_swapped_pcb)["file a_board.kicad_pcb"] is not None

    # 7. Literal <ID0> placeholder spoofing in PCB -> FAILS
    got_spoof_pcb = dict(got_fresh_ok)
    got_spoof_pcb["a_board.kicad_pcb"] = got_fresh_ok["a_board.kicad_pcb"].replace(
        f_sa.encode(), b"<ID0>"
    )
    assert _run_check(exp_multi, got_spoof_pcb)["file a_board.kicad_pcb"] is not None

    # 8. Legacy .sch files rewritten in place as (kicad_sch ...) also enforce cross-file UUIDs
    exp_legacy = {
        "parent.sch": _parent_sch(u_root, u_sheet_a, u_sheet_b),
        "child_a.sch": _child_sch(u_child_a, u_root, u_sheet_a, u_sym_a, "R1"),
    }
    got_legacy_ok = {
        "parent.sch": _parent_sch(f_root, f_sa, f_sb),
        "child_a.sch": _child_sch(f_ca, f_root, f_sa, f_syma, "R1"),
    }
    got_legacy_bad = {
        "parent.sch": _parent_sch(f_root, f_sa, f_sb),
        "child_a.sch": _child_sch(
            f_ca, f_root, "ffffffff-ffff-ffff-ffff-ffffffffffff", f_syma, "R1"
        ),
    }
    assert all(v is None for v in _run_check(exp_legacy, got_legacy_ok).values())
    assert any(v is not None for v in _run_check(exp_legacy, got_legacy_bad).values())

    # 9. Multi-file zip archive with hierarchical schematics enforces cross-file UUIDs too
    def _zip_bytes(mapping: dict[str, bytes]) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            for k, v in mapping.items():
                zf.writestr(k, v)
        return buf.getvalue()

    exp_zip = _zip_bytes(
        {
            "parent.kicad_sch": exp_multi["parent.kicad_sch"],
            "child_a.kicad_sch": exp_multi["child_a.kicad_sch"],
        }
    )
    p_zip = tmp_path / "hier.zip"
    p_zip.write_bytes(
        _zip_bytes(
            {
                "parent.kicad_sch": got_fresh_ok["parent.kicad_sch"],
                "child_a.kicad_sch": got_fresh_ok["child_a.kicad_sch"],
            }
        )
    )
    assert C.compare_file(exp_zip, str(p_zip), "out/hier.zip", "/e", "/g") is None
    p_zip.write_bytes(
        _zip_bytes(
            {
                "parent.kicad_sch": got_fresh_ok["parent.kicad_sch"],
                "child_a.kicad_sch": got_broken_child["child_a.kicad_sch"],
            }
        )
    )
    assert C.compare_file(exp_zip, str(p_zip), "out/hier.zip", "/e", "/g") is not None

    # 10. Unstable schematic does not poison shared UUID canonicalization of stable files
    exp_with_unstable = {
        "a_unstable.kicad_sch": _child_sch(u_child_b, u_root, u_sheet_b, u_sym_b, "R9"),
        "child_a.kicad_sch": exp_multi["child_a.kicad_sch"],
        "parent.kicad_sch": exp_multi["parent.kicad_sch"],
    }
    got_with_unstable = {
        # Extra symbol with extra UUID inside unstable file must not shift IDs of stable files
        "a_unstable.kicad_sch": exp_with_unstable["a_unstable.kicad_sch"].replace(
            b"\n)\n",
            b'\n  (symbol (uuid "dddddddd-dddd-dddd-dddd-dddddddddddd"))\n)\n',
        ),
        "child_a.kicad_sch": got_fresh_ok["child_a.kicad_sch"],
        "parent.kicad_sch": got_fresh_ok["parent.kicad_sch"],
    }
    res_unst = _run_check(
        exp_with_unstable,
        got_with_unstable,
        unstable=frozenset({"file a_unstable.kicad_sch"}),
    )
    assert res_unst["file child_a.kicad_sch"] is None
    assert res_unst["file parent.kicad_sch"] is None


def test_single_file_upgrade_seeds_uuid_maps_from_unchanged_inputs(tmp_path: Path):
    u_root = "11111111-1111-1111-1111-111111111111"
    u_sheet = "22222222-2222-2222-2222-222222222222"
    u_child = "33333333-3333-3333-3333-333333333333"
    u_sym_r1 = "44444444-4444-4444-4444-444444444444"
    u_sym_r2 = "55555555-5555-5555-5555-555555555555"
    u_wire = "66666666-6666-6666-6666-666666666666"
    u_fp_r1 = "77777777-7777-7777-7777-777777777777"
    u_fp_r2 = "88888888-8888-8888-8888-888888888888"

    parent_sch = (
        f"(kicad_sch (version 20250114)\n"
        f'  (uuid "{u_root}")\n'
        f"  (sheet (at 10 10) (size 20 20)\n"
        f'    (uuid "{u_sheet}")\n'
        f'    (property "Sheetname" "Sub")\n'
        f'    (property "Sheetfile" "child.kicad_sch")\n'
        f'    (instances (project "p" (path "/{u_root}" (page "2"))))\n'
        f"  )\n"
        f")\n"
    ).encode()

    def _child_sch(
        sym1: str, sym2: str, sheet: str = u_sheet, wire: str = u_wire
    ) -> bytes:
        return (
            f"(kicad_sch (version 20250114)\n"
            f'  (uuid "{u_child}")\n'
            f'  (wire (pts (xy 0 0) (xy 10 0)) (uuid "{wire}"))\n'
            f'  (symbol (lib_id "Device:R") (at 10 10 0)\n'
            f'    (uuid "{sym1}")\n'
            f'    (instances (project "p" (path "/{u_root}/{sheet}" (reference "R1") (unit 1))))\n'
            f"  )\n"
            f'  (symbol (lib_id "Device:R") (at 30 10 0)\n'
            f'    (uuid "{sym2}")\n'
            f'    (instances (project "p" (path "/{u_root}/{sheet}" (reference "R2") (unit 1))))\n'
            f"  )\n"
            f")\n"
        ).encode()

    def _board_pcb(
        fp1: str,
        fp2: str,
        p1: str,
        p2: str,
        *,
        sheet: str = u_sheet,
        reverse: bool = False,
    ) -> bytes:
        b1 = (
            f'  (footprint "R_0603" (layer "F.Cu") (at 10 10)\n'
            f'    (uuid "{fp1}")\n'
            f'    (path "/{sheet}/{p1}")\n'
            f"  )\n"
        )
        b2 = (
            f'  (footprint "R_0603" (layer "F.Cu") (at 30 10)\n'
            f'    (uuid "{fp2}")\n'
            f'    (path "/{sheet}/{p2}")\n'
            f"  )\n"
        )
        body = (b2 + b1) if reverse else (b1 + b2)
        return f"(kicad_pcb\n  (version 20241229)\n{body})\n".encode()

    def _run_upgrade_check(
        input_files: dict[str, bytes],
        expected_outputs: dict[str, bytes],
        got_outputs: dict[str, bytes],
        *,
        invariants: frozenset[str] = frozenset(),
    ) -> dict[str, str | None]:
        files_dir = tmp_path / f"upg_blobs_{time.time_ns()}"
        files_dir.mkdir()
        in_hashes = {
            rel: _store_blob(files_dir, data) for rel, data in input_files.items()
        }
        out_hashes = {
            rel: _store_blob(files_dir, data) for rel, data in expected_outputs.items()
        }
        rec = R.Record(
            id="upg",
            family="upgrade",
            argv=["pcb", "upgrade"],
            root="/rec/p",
            home="/rec/home",
            input=in_hashes,
            output=out_hashes,
            removed=[],
            exit=0,
            stdout="",
            stderr="",
            seconds=0.1,
            blob=lambda h: str(files_dir / h[:2] / f"{h}.gz"),
        )
        run_root = tmp_path / f"upg_run_{time.time_ns()}"
        run_root.mkdir()
        for rel, data in input_files.items():
            dst = run_root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(data)
        before = R.tree(str(run_root))
        for rel, data in got_outputs.items():
            dst = run_root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(data)
        after = R.tree(str(run_root))

        class FakeRun:
            def __init__(self):
                self.rec = rec
                self.root = str(run_root)
                self.home = str(tmp_path / "home")
                self.rc = 0
                self.out = b""
                self.err = b""
                self.timed_out = False
                self.out_truncated = False
                self.err_truncated = False
                self.fs_error = None
                self.before = before
                self.after = after

            def written(self):
                return {
                    rel: h for rel, h in self.after.items() if self.before.get(rel) != h
                }

            def removed(self):
                return []

        return R.check(FakeRun(), invariants=invariants)

    # 1. Single-file `pcb upgrade`: only board.kicad_pcb is written; schematics are unchanged inputs
    exp_pcb = _board_pcb(u_fp_r1, u_fp_r2, u_sym_r1, u_sym_r2)
    pcb_inputs = {
        "parent.kicad_sch": parent_sch,
        "child.kicad_sch": _child_sch(u_sym_r1, u_sym_r2),
        "board.kicad_pcb": b"(kicad_pcb (version 20211014))\n",
        "legacy_notes.sch": b"EESchema Schematic File Version 4\n$EndSCHEMATC\n",
        "preview.bin": b"\x89PNG\r\n\x1a\n\x00\xff\xfe",
    }
    # Gold vs gold passes
    assert all(
        v is None
        for v in _run_upgrade_check(
            pcb_inputs, {"board.kicad_pcb": exp_pcb}, {"board.kicad_pcb": exp_pcb}
        ).values()
    )
    # Clean-room upgrade with fresh footprint own UUIDs + reordered footprints, preserving paths -> PASSES
    got_pcb_valid = _board_pcb(
        "aaaaaaaa-0000-0000-0000-000000000001",
        "aaaaaaaa-0000-0000-0000-000000000002",
        u_sym_r1,
        u_sym_r2,
        reverse=True,
    )
    assert all(
        v is None
        for v in _run_upgrade_check(
            pcb_inputs, {"board.kicad_pcb": exp_pcb}, {"board.kicad_pcb": got_pcb_valid}
        ).values()
    )
    assert all(
        v is None
        for v in _run_upgrade_check(
            pcb_inputs,
            {"board.kicad_pcb": exp_pcb},
            {"board.kicad_pcb": got_pcb_valid},
            invariants=frozenset({"file board.kicad_pcb"}),
        ).values()
    )
    # Swapping R1 and R2 schematic sheet paths -> FAILS (both normal & invariant)
    got_pcb_swapped = _board_pcb(u_fp_r1, u_fp_r2, u_sym_r2, u_sym_r1)
    assert (
        _run_upgrade_check(
            pcb_inputs,
            {"board.kicad_pcb": exp_pcb},
            {"board.kicad_pcb": got_pcb_swapped},
        )["file board.kicad_pcb"]
        is not None
    )
    assert (
        _run_upgrade_check(
            pcb_inputs,
            {"board.kicad_pcb": exp_pcb},
            {"board.kicad_pcb": got_pcb_swapped},
            invariants=frozenset({"file board.kicad_pcb"}),
        )["file board.kicad_pcb"]
        is not None
    )
    # Pointing R1's path to a nonexistent UUID -> FAILS
    got_pcb_nonexistent = _board_pcb(
        u_fp_r1, u_fp_r2, "ffffffff-ffff-ffff-ffff-ffffffffffff", u_sym_r2
    )
    assert (
        _run_upgrade_check(
            pcb_inputs,
            {"board.kicad_pcb": exp_pcb},
            {"board.kicad_pcb": got_pcb_nonexistent},
        )["file board.kicad_pcb"]
        is not None
    )

    # 2. Single-file `sch upgrade`: only child.kicad_sch is written; board.kicad_pcb & parent are unchanged
    exp_child = _child_sch(u_sym_r1, u_sym_r2)
    sch_inputs = {
        "parent.kicad_sch": parent_sch,
        "child.kicad_sch": b"(kicad_sch (version 20211123))\n",
        "board.kicad_pcb": exp_pcb,
    }
    # Gold vs gold and fresh unrelated wire UUID both PASS
    assert all(
        v is None
        for v in _run_upgrade_check(
            sch_inputs, {"child.kicad_sch": exp_child}, {"child.kicad_sch": exp_child}
        ).values()
    )
    got_child_fresh_wire = _child_sch(
        u_sym_r1, u_sym_r2, wire="bbbbbbbb-0000-0000-0000-000000000001"
    )
    assert all(
        v is None
        for v in _run_upgrade_check(
            sch_inputs,
            {"child.kicad_sch": exp_child},
            {"child.kicad_sch": got_child_fresh_wire},
        ).values()
    )
    # Swapping R1 and R2 symbol UUIDs -> FAILS
    got_child_swapped = _child_sch(u_sym_r2, u_sym_r1)
    assert (
        _run_upgrade_check(
            sch_inputs,
            {"child.kicad_sch": exp_child},
            {"child.kicad_sch": got_child_swapped},
        )["file child.kicad_sch"]
        is not None
    )
    # Regenerating R1's symbol UUID (breaking unchanged PCB path link) -> FAILS
    got_child_broken_sym = _child_sch("cccccccc-0000-0000-0000-000000000001", u_sym_r2)
    assert (
        _run_upgrade_check(
            sch_inputs,
            {"child.kicad_sch": exp_child},
            {"child.kicad_sch": got_child_broken_sym},
        )["file child.kicad_sch"]
        is not None
    )
    # Breaking sheet UUID reference to unchanged parent.kicad_sch -> FAILS
    got_child_broken_sheet = _child_sch(
        u_sym_r1, u_sym_r2, sheet="dddddddd-0000-0000-0000-000000000001"
    )
    assert (
        _run_upgrade_check(
            sch_inputs,
            {"child.kicad_sch": exp_child},
            {"child.kicad_sch": got_child_broken_sheet},
        )["file child.kicad_sch"]
        is not None
    )

    # 3. Already-upgraded legacy `.sch` file (s-expression content) in unchanged inputs also seeds UUIDs
    legacy_sexpr_inputs = {
        "child.sch": exp_child,
        "board.kicad_pcb": b"(kicad_pcb (version 20211014))\n",
    }
    assert all(
        v is None
        for v in _run_upgrade_check(
            legacy_sexpr_inputs,
            {"board.kicad_pcb": exp_pcb},
            {"board.kicad_pcb": got_pcb_valid},
        ).values()
    )
    assert (
        _run_upgrade_check(
            legacy_sexpr_inputs,
            {"board.kicad_pcb": exp_pcb},
            {"board.kicad_pcb": got_pcb_swapped},
        )["file board.kicad_pcb"]
        is not None
    )


def test_drc_erc_report_item_schema_validation_before_normalising(tmp_path: Path):
    u1 = "11111111-1111-1111-1111-111111111111"
    u2 = "22222222-2222-2222-2222-222222222222"
    u3 = "33333333-3333-3333-3333-333333333333"
    u4 = "44444444-4444-4444-4444-444444444444"
    u5 = "55555555-5555-5555-5555-555555555555"
    ua = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
    ub = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
    uc = "cccccccc-cccc-cccc-cccc-cccccccccccc"

    ref_dir = tmp_path / "exp_proj"
    ref_dir.mkdir()
    (ref_dir / "board.kicad_pcb").write_text(
        "(kicad_pcb (version 20260101)\n"
        '  (net 0 "")\n'
        '  (net 1 "GND")\n'
        '  (net 2 "VCC")\n'
        '  (net 3 "HV")\n'
        '  (footprint "Connector:PinHeader" (layer "F.Cu") (at 102.5 85.0)\n'
        '    (property "Reference" "J1")\n'
        f'    (pad "1" thru_hole circle (at 0 0) (size 1.6 1.6) (net 1 "GND") (uuid "{u1}"))\n'
        "  )\n"
        '  (footprint "Resistor:R_0603" (layer "F.Cu") (at 99.0 80.5)\n'
        '    (property "Reference" "R1")\n'
        f'    (pad "2" smd rect (at 0 0) (size 1.0 1.0) (net 1 "GND") (uuid "{ub}"))\n'
        "  )\n"
        '  (footprint "Package:SOIC" (layer "F.Cu") (at 50.5 50.0)\n'
        '    (property "Reference" "U1")\n'
        f'    (pad "1" smd rect (at 0 0) (size 1.0 1.0) (net 2 "VCC") (uuid "{u5}"))\n'
        "  )\n"
        f'  (segment (start 110.0 90.0) (end 122.3456 90.0) (width 0.25) (layer "F.Cu") (net 1) (uuid "{u2}"))\n'
        '  (segment (start 102.5 85.0) (end 99.0 80.5) (width 0.25) (layer "F.Cu") (net 1))\n'
        '  (segment (start 115.0 90.0) (end 115.0 92.25) (width 0.25) (layer "F.Cu") (net 1))\n'
        f'  (segment (start 50.0 50.0) (end 53.0 50.0) (width 0.25) (layer "F.Cu") (net 1) (uuid "{uc}"))\n'
        f'  (segment (start 10.0 20.0) (end 15.0 20.0) (width 0.25) (layer "F.Cu") (net 3) (uuid "{u3}"))\n'
        f'  (via (at 115.0 92.25) (size 0.8) (drill 0.4) (layers "F.Cu" "B.Cu") (net 1) (uuid "{ua}"))\n'
        '  (gr_rect (start 49.5 49.5) (end 51.5 50.5) (layer "F.Mask"))\n'
        ")\n",
        encoding="utf-8",
    )
    (ref_dir / "sheet.kicad_sch").write_text(
        "(kicad_sch (version 20260101)\n"
        "  (lib_symbols\n"
        '    (symbol "power:GND"\n'
        '      (symbol "GND_0_1"\n'
        '        (pin power_in line (at 0 0 90) (length 0) (name "GND") (number "1"))\n'
        "      )\n"
        "    )\n"
        "  )\n"
        '  (symbol (lib_id "power:GND") (at 127.0 88.9 0)\n'
        '    (property "Reference" "#PWR01")\n'
        f'    (pin "1" (uuid "{u1}"))\n'
        "  )\n"
        '  (symbol (lib_id "power:GND") (at 150.0 40.0 0)\n'
        '    (property "Reference" "#PWR02")\n'
        f'    (pin "1" (uuid "{u2}"))\n'
        "  )\n"
        ")\n",
        encoding="utf-8",
    )

    def _cmp_json(exp_obj: dict, got_obj: dict, rel: str = "drc.json") -> str | None:
        eb = json.dumps(exp_obj, indent=2).encode()
        gp = tmp_path / f"rep_{time.time_ns()}.json"
        gp.write_bytes(json.dumps(got_obj, indent=2).encode())
        return C.compare_file(eb, str(gp), rel, str(ref_dir), "/got/proj")

    def _drc_report(unconn_items: list, bridge_items: list | None = None) -> dict:
        rep = {
            "$schema": "https://schemas.kicad.org/drc.v1.json",
            "source": "board.kicad_pcb",
            "violations": [
                {
                    "type": "creepage",
                    "description": "Creepage violation (minimum 2.0000 mm; actual 1.9500 mm)",
                    "severity": "error",
                    "items": [
                        {
                            "description": "Track [HV] on F.Cu, length 5.0 mm",
                            "pos": {"x": 10.0, "y": 20.0},
                            "uuid": u3,
                        },
                        {
                            "description": "PTH pad 1 [GND] of J1",
                            "pos": {"x": 12.0, "y": 20.0},
                            "uuid": u4,
                        },
                    ],
                }
            ],
            "unconnected_items": [
                {
                    "type": "unconnected_items",
                    "description": "Missing connection between items",
                    "severity": "error",
                    "items": unconn_items,
                }
            ],
        }
        if bridge_items is not None:
            rep["violations"].append(
                {
                    "type": "solder_mask_bridge",
                    "description": "Solder mask aperture bridges items with different nets",
                    "severity": "error",
                    "items": bridge_items,
                }
            )
        return rep

    gold_unconn = [
        {
            "description": "PTH pad 1 [GND] of J1",
            "pos": {"x": 102.5, "y": 85.0},
            "uuid": u1,
        },
        {
            "description": "Track [GND] on F.Cu, length 12.3456 mm",
            "pos": {"x": 110.0, "y": 90.0},
            "uuid": u2,
        },
    ]
    gold_bridge = [
        {
            "description": "Graphic rectangle on F.Mask",
            "pos": {"x": 50.0, "y": 50.0},
            "uuid": "00000000-0000-0000-0000-000000000000",
        },
        {
            "description": "SMD pad 1 [VCC] of U1",
            "pos": {"x": 50.5, "y": 50.0},
            "uuid": u5,
        },
    ]
    exp_drc = _drc_report(gold_unconn, gold_bridge)

    # 1. Valid nondeterministic item selection/reordering & creepage actual jitter -> PASSES
    alt_unconn = [
        {
            "description": "Via [GND] on F.Cu - B.Cu",
            "pos": {"x": 115, "y": 92.25},
            "uuid": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
        },
        {
            "description": "SMD pad 2 [GND] of R1",
            "pos": {"x": 99.0, "y": 80.5},
            "uuid": "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
        },
    ]
    alt_bridge = [
        {
            "description": "Track [GND] on F.Cu, length 3.0 mm",
            "pos": {"x": 51.0, "y": 50.0},
            "uuid": "cccccccc-cccc-cccc-cccc-cccccccccccc",
        },
        {
            "description": "Graphic rectangle on F.Mask",
            "pos": {"x": 50.1, "y": 50.2},
            "uuid": "00000000-0000-0000-0000-000000000000",
        },
    ]
    got_valid = _drc_report(alt_unconn, alt_bridge)
    got_valid["violations"][0]["description"] = (
        "Creepage violation (minimum 2.0000 mm; actual 1.9812 mm)"
    )
    assert _cmp_json(exp_drc, got_valid) is None

    # 2. Stripped / malformed DRC items MUST FAIL
    bad_unconn_variants = [
        [
            {"description": "[GND]"},
            gold_unconn[1],
        ],  # stripped item (missing pos, uuid, item text)
        [
            {"description": "PTH pad 1 [GND] of J1", "uuid": u1},
            gold_unconn[1],
        ],  # missing pos
        [
            {"description": "PTH pad 1 [GND] of J1", "pos": {"x": 10.0}, "uuid": u1},
            gold_unconn[1],
        ],  # pos missing y
        [
            {
                "description": "PTH pad 1 [GND] of J1",
                "pos": {"x": "10.0", "y": 20.0},
                "uuid": u1,
            },
            gold_unconn[1],
        ],  # non-numeric pos
        [
            {
                "description": "PTH pad 1 [GND] of J1",
                "pos": {"x": True, "y": 20.0},
                "uuid": u1,
            },
            gold_unconn[1],
        ],  # bool pos
        [
            {"description": "PTH pad 1 [GND] of J1", "pos": {"x": 10.0, "y": 20.0}},
            gold_unconn[1],
        ],  # missing uuid
        [
            {
                "description": "PTH pad 1 [GND] of J1",
                "pos": {"x": 10.0, "y": 20.0},
                "uuid": "not-a-uuid",
            },
            gold_unconn[1],
        ],  # invalid uuid
        [
            {
                "description": "PTH pad 1 [GND] of J1",
                "pos": {"x": 10.0, "y": 20.0},
                "uuid": "",
            },
            gold_unconn[1],
        ],  # empty uuid
        [
            {
                "description": "PTH pad 1 [GND] of J1",
                "pos": {"x": 10.0, "y": 20.0},
                "uuid": "00000000-0000-0000-0000-000000000000",
            },
            gold_unconn[1],
        ],  # nil uuid where gold has non-nil uuid
        [
            {
                "description": "[GND]",
                "pos": {"x": 10.0, "y": 20.0},
                "uuid": u1,
            },
            gold_unconn[1],
        ],  # bare net tag with no item identity
        [
            {
                "description": {"has_item": True, "net": "[GND]"},
                "pos": {"x": "<NUM>", "y": "<NUM>"},
                "uuid": "<UUID>",
            },
            gold_unconn[1],
        ],  # spoofed normalised tokens
    ]
    for variant in bad_unconn_variants:
        assert _cmp_json(exp_drc, _drc_report(variant, gold_bridge)) is not None, (
            variant
        )

    # 3. Stripped solder_mask_bridge items MUST FAIL
    bad_bridge_variants = [
        [gold_bridge[0], {}],
        [gold_bridge[0], {"description": "[VCC]"}],
        [
            gold_bridge[0],
            {"description": "[VCC]", "pos": {"x": 1.0, "y": 2.0}, "uuid": u5},
        ],
        [
            {"description": "Graphic rectangle on F.Mask"},
            gold_bridge[1],
        ],  # mask item missing pos/uuid
    ]
    for variant in bad_bridge_variants:
        assert _cmp_json(exp_drc, _drc_report(gold_unconn, variant)) is not None, (
            variant
        )

    # 4. ERC JSON (`power_pin_not_driven`) validates item schema too
    exp_erc = {
        "$schema": "https://schemas.kicad.org/erc.v1.json",
        "sheets": [
            {
                "path": "/",
                "violations": [
                    {
                        "type": "power_pin_not_driven",
                        "description": "Input Power pin not driven",
                        "severity": "error",
                        "items": [
                            {
                                "description": "Symbol #PWR01 Pin 1 [GND, Power input, Line]",
                                "pos": {"x": 127.0, "y": 88.9},
                                "uuid": u1,
                            }
                        ],
                    }
                ],
            }
        ],
    }
    got_erc_ok = {
        "$schema": "https://schemas.kicad.org/erc.v1.json",
        "sheets": [
            {
                "path": "/",
                "violations": [
                    {
                        "type": "power_pin_not_driven",
                        "description": "Input Power pin not driven",
                        "severity": "error",
                        "items": [
                            {
                                "description": "Symbol #PWR02 Pin 1 [GND, Power input, Line]",
                                "pos": {"x": 150.0, "y": 40.0},
                                "uuid": u2,
                            }
                        ],
                    }
                ],
            }
        ],
    }
    got_erc_stripped = {
        "$schema": "https://schemas.kicad.org/erc.v1.json",
        "sheets": [
            {
                "path": "/",
                "violations": [
                    {
                        "type": "power_pin_not_driven",
                        "description": "Input Power pin not driven",
                        "severity": "error",
                        "items": [{"description": "[GND, Power input, Line]"}],
                    }
                ],
            }
        ],
    }
    assert _cmp_json(exp_erc, got_erc_ok, "erc.json") is None
    assert _cmp_json(exp_erc, got_erc_stripped, "erc.json") is not None

    # 5. DRC text reports also require valid @(x, y): <item> format
    def _cmp_txt(exp_txt: str, got_txt: str) -> str | None:
        gp = tmp_path / f"rep_{time.time_ns()}.rpt"
        gp.write_text(got_txt, encoding="utf-8")
        return C.compare_file(exp_txt.encode(), str(gp), "drc.rpt", str(ref_dir), "/g")

    exp_rpt = (
        "** Drc report for board.kicad_pcb **\n"
        "[unconnected_items]: Missing connection between items\n"
        "    @(102.5000 mm, 85.0000 mm): PTH pad 1 [GND] of J1\n"
        "    @(110.0000 mm, 90.0000 mm): Track [GND] on F.Cu, length 12.3456 mm\n"
        "[solder_mask_bridge]: Solder mask aperture bridges items\n"
        "    @(50.0000 mm, 50.0000 mm): Graphic rectangle on F.Mask\n"
        "    @(50.5000 mm, 50.0000 mm): SMD pad 1 [VCC] of U1\n"
    )
    got_rpt_ok = (
        "** Drc report for board.kicad_pcb **\n"
        "[unconnected_items]: Missing connection between items\n"
        "    @(115.0000 mm, 92.2500 mm): Via [GND] on F.Cu - B.Cu\n"
        "    @(99.0000 mm, 80.5000 mm): SMD pad 2 [GND] of R1\n"
        "[solder_mask_bridge]: Solder mask aperture bridges items\n"
        "    @(50.0000 mm, 50.0000 mm): Graphic rectangle on F.Mask\n"
        "    @(51.0000 mm, 50.0000 mm): Track [GND] on F.Cu\n"
    )
    assert _cmp_txt(exp_rpt, got_rpt_ok) is None
    for bad_line in (
        "    @(): [GND]",
        "    @(bad, bad): [GND]",
        "    @(102.5000 mm, 85.0000 mm): [GND]",
        "    @(<NUM> mm, <NUM> mm): <item> [GND]",
    ):
        bad_rpt = exp_rpt.replace(
            "    @(102.5000 mm, 85.0000 mm): PTH pad 1 [GND] of J1", bad_line
        )
        assert _cmp_txt(exp_rpt, bad_rpt) is not None, bad_line
    for bad_bridge_line in (
        "    @(",
        "    @(50.5000 mm, 50.0000 mm): [VCC]",
        "    @(<NUM> mm, <NUM> mm): <bridged item>",
    ):
        bad_rpt = exp_rpt.replace(
            "    @(50.5000 mm, 50.0000 mm): SMD pad 1 [VCC] of U1", bad_bridge_line
        )
        assert _cmp_txt(exp_rpt, bad_rpt) is not None, bad_bridge_line


def test_compare_image_3d_pcb_color_shift_and_missing_labels():
    from PIL import Image

    def _png(arr: np.ndarray, mode: str = "RGB") -> bytes:
        buf = io.BytesIO()
        Image.fromarray(arr, mode=mode).save(buf, "PNG")
        return buf.getvalue()

    def _draw_label(arr: np.ndarray, y0: int, x0: int, color: tuple) -> None:
        """Draw a compact ~18-pixel 'R1'-like silkscreen glyph cluster inside an 8x8 box
        (strictly below MAX_IN_BLOCK=32 so legacy worst_block alone never catches it)."""
        pts = [
            # 'R' stem & loop (12 px)
            (0, 0),
            (1, 0),
            (2, 0),
            (3, 0),
            (4, 0),
            (0, 1),
            (0, 2),
            (1, 2),
            (2, 1),
            (2, 2),
            (3, 1),
            (4, 2),
            # digit stroke (6 px)
            (0, 5),
            (1, 5),
            (2, 5),
            (3, 5),
            (4, 5),
            (4, 4),
        ]
        for dy, dx in pts:
            arr[y0 + dy, x0 + dx] = color

    # 480x270 PCB render: ~70,751 green board pixels (20, 87, 58) on light background
    # 352 x 201 = 70,752 pixels (exact scale of the confirmed blocker!)
    base = np.full((270, 480, 3), (235, 238, 242), dtype=np.uint8)
    by0, by1, bx0, bx1 = 34, 235, 64, 416
    base[by0:by1, bx0:bx1] = (20, 87, 58)
    label_coords = [
        (60 + (i // 5) * 80, 96 + (i % 5) * 64) for i in range(10)
    ]  # 10 R1..R10 labels
    for ly, lx in label_coords:
        _draw_label(base, ly, lx, (230, 230, 230))
    png_base = _png(base)

    # 1. Recoloring 70,751 green board pixels (20,87,58) -> teal (10,84,98) MUST FAIL
    #    (even though max channel diff = 40 <= NOISE 48 and 4-channel MAE = 7.23 <= 8.0)
    teal = base.copy()
    green_mask = (base[..., 0] == 20) & (base[..., 1] == 87) & (base[..., 2] == 58)
    teal[green_mask] = (10, 84, 98)
    err_teal = M.compare_image(png_base, _png(teal))
    assert err_teal is not None

    # 2. Regional color shift on a 12% sub-region of the board (+30 blue, global shift ~3.6) MUST FAIL
    regional = base.copy()
    regional[110:210, 120:280] = (15, 84, 88)
    for ly, lx in label_coords:
        if 110 <= ly < 205 and 120 <= lx < 275:
            _draw_label(regional, ly, lx, (230, 230, 230))
    assert M.compare_image(png_base, _png(regional)) is not None

    # 3. Removing all 10 R1-R10 silkscreen labels (180 px total < 0.5% share, 18 < 32/block) MUST FAIL
    no_labels = base.copy()
    for ly, lx in label_coords:
        no_labels[ly : ly + 6, lx : lx + 7] = (20, 87, 58)
    err_labels = M.compare_image(png_base, _png(no_labels))
    assert err_labels is not None

    # 4. Clean-room tolerances MUST ALL PASS:
    # 4a. 1-px shifted silkscreen labels (independent renderer subpixel/AA offset)
    shifted_1px = no_labels.copy()
    for ly, lx in label_coords:
        _draw_label(shifted_1px, ly + 1, lx + 1, (230, 230, 230))
    assert M.compare_image(png_base, _png(shifted_1px)) is None

    # 4b. 2-px shifted silkscreen labels + dimmer silkscreen (185 vs 230)
    shifted_2px = no_labels.copy()
    for ly, lx in label_coords:
        _draw_label(shifted_2px, ly + 2, lx, (185, 185, 185))
    assert M.compare_image(png_base, _png(shifted_2px)) is None

    # 4c. Mild global lighting difference (+5 levels) + Monte Carlo raytracer noise (+/- 6)
    rng = np.random.default_rng(42)
    lit_noisy = np.clip(
        base.astype(np.int16)
        + 5
        + rng.integers(-6, 7, size=base.shape, dtype=np.int16),
        0,
        255,
    ).astype(np.uint8)
    assert M.compare_image(png_base, _png(lit_noisy)) is None

    # 4d. 120 isolated single-pixel raytracer fireflies across the board (non-adjacent)
    fireflies = base.copy()
    for idx in range(120):
        fy = by0 + 6 + (idx // 15) * 22
        fx = bx0 + 6 + (idx % 15) * 22
        if fy < by1 - 6 and fx < bx1 - 6:
            fireflies[fy, fx] = (250, 250, 250)
    assert M.compare_image(png_base, _png(fireflies)) is None

    # 4e. Thin shadow rim difference on green board (52-level darkening <= FEATURE_CONTRAST,
    #     16 px per 8x8 block < MAX_IN_BLOCK=32, 48 px total >= MAX_MISSING_FEATURE_PIXELS)
    with_shadow = base.copy()
    with_shadow[180:182, 100:124] = (8, 35, 23)
    assert M.compare_image(_png(with_shadow), png_base) is None

    # 5. Transparent-background 480x270 PCB render: hidden RGB under alpha=0 passes,
    #    green->teal and removed labels still fail
    rgba_base = np.zeros((270, 480, 4), dtype=np.uint8)
    rgba_base[by0:by1, bx0:bx1] = (20, 87, 58, 255)
    for ly, lx in label_coords:
        _draw_label(rgba_base, ly, lx, (230, 230, 230, 255))
    rgba_hidden_rgb = rgba_base.copy()
    rgba_hidden_rgb[rgba_hidden_rgb[..., 3] == 0, :3] = (17, 220, 195)
    assert (
        M.compare_image(_png(rgba_base, "RGBA"), _png(rgba_hidden_rgb, "RGBA")) is None
    )

    rgba_teal = rgba_base.copy()
    rgba_green = (
        (rgba_base[..., 0] == 20)
        & (rgba_base[..., 1] == 87)
        & (rgba_base[..., 2] == 58)
        & (rgba_base[..., 3] == 255)
    )
    rgba_teal[rgba_green] = (10, 84, 98, 255)
    assert M.compare_image(_png(rgba_base, "RGBA"), _png(rgba_teal, "RGBA")) is not None

    rgba_no_labels = rgba_base.copy()
    for ly, lx in label_coords:
        rgba_no_labels[ly : ly + 6, lx : lx + 7] = (20, 87, 58, 255)
    assert (
        M.compare_image(_png(rgba_base, "RGBA"), _png(rgba_no_labels, "RGBA"))
        is not None
    )


def test_progress_stripping_only_complete_stream_lines_not_files(tmp_path: Path):
    """AUD-01: Rendering progress lines must NEVER be stripped from exported files
    (.kicad_pcb, .kicad_sch, text reports), and in stdout/stderr streams only complete
    progress lines may be stripped (not prefixes of non-progress lines)."""
    board = (
        "(kicad_pcb\n"
        "  (version 20260101)\n"
        '  (net 1 "GND")\n'
        '  (segment (start 0 0) (end 10 0) (width 1) (layer "F.Cu") (net 1))\n'
        ")\n"
    )
    # 1. Progress prefix corrupting a board line MUST FAIL
    p_prefix = tmp_path / "prefix.kicad_pcb"
    p_prefix.write_text(
        board.replace("  (segment", "Rendering: 10 %  (segment"), encoding="utf-8"
    )
    assert (
        C.compare_file(board.encode(), str(p_prefix), "board.kicad_pcb", "/ref", "/run")
        is not None
    )

    # 2. Standalone progress line inserted into board / schematic / exported text MUST FAIL
    p_line = tmp_path / "line.kicad_pcb"
    p_line.write_text("Rendering: 10 %\n" + board, encoding="utf-8")
    assert (
        C.compare_file(board.encode(), str(p_line), "board.kicad_pcb", "/ref", "/run")
        is not None
    )

    sch = '(kicad_sch\n  (version 20260101)\n  (generator "eeschema")\n)\n'
    p_sch = tmp_path / "sheet.kicad_sch"
    p_sch.write_text(
        sch.replace("  (generator", "Rendering: 55 %\n  (generator"), encoding="utf-8"
    )
    assert (
        C.compare_file(sch.encode(), str(p_sch), "sheet.kicad_sch", "/ref", "/run")
        is not None
    )

    txt = "Ref,Val,Footprint\nR1,10k,R_0603\n"
    p_csv = tmp_path / "bom.csv"
    p_csv.write_text("Rendering: 100 %\n" + txt, encoding="utf-8")
    assert (
        C.compare_file(txt.encode(), str(p_csv), "bom.csv", "/ref", "/run") is not None
    )

    # 3. Invariant board comparison also rejects injected progress lines/prefixes
    assert (
        C.compare_invariant_file(
            board.encode(), str(p_prefix), "board.kicad_pcb", "/ref", "/run"
        )
        is not None
    )
    assert (
        C.compare_invariant_file(
            board.encode(), str(p_line), "board.kicad_pcb", "/ref", "/run"
        )
        is not None
    )

    # 4. Stream comparison strips complete Rendering progress lines (LF/CRLF/EOF)
    assert (
        C.compare_stream(
            "Rendering: 12 %\nRendering: 99 %\nDone\n",
            "Rendering: 45 %\r\nDone\nRendering: 100 %",
            "/ref",
            "/run",
        )
        is None
    )
    # 5. Stream comparison MUST NOT strip partial progress prefixes or trailing junk
    assert (
        C.compare_stream("Done\n", "Rendering: 10 % Done\n", "/ref", "/run") is not None
    )
    assert (
        C.compare_stream("Done\n", "prefix Rendering: 10 %\nDone\n", "/ref", "/run")
        is not None
    )


def test_drc_unconnected_items_reject_fabricated_origin_and_duplicate_endpoints(
    tmp_path: Path,
):
    """AUD-02: DRC unconnected_items (both .rpt and JSON) must reject swapped coordinates,
    fabricated coordinates ((0, 0)/(0, 1)), fabricated descriptions, duplicate endpoints,
    and duplicate UUIDs while accepting endpoint reordering and legitimate KiCad
    nondeterministic endpoint selection validated against the actual board."""
    u1 = "11111111-1111-4111-8111-111111111111"
    u2 = "22222222-2222-4222-8222-222222222222"
    u3 = "33333333-3333-4333-8333-333333333333"
    u4 = "44444444-4444-4444-8444-444444444444"
    u5 = "55555555-5555-4555-8555-555555555555"
    u6 = "66666666-6666-4666-8666-666666666666"
    u7 = "77777777-7777-4777-8777-777777777777"

    # Trusted reference board containing R4 (pad 2 at 100,85), R2 (pad 1 at 50,45),
    # J1 (pad 1 at 112.5,70 via 90-deg footprint rotation), U1 (pad 3 at 120,75),
    # a track on GND, a via on GND, and a zone on GND.
    ref_dir = tmp_path / "ref_board"
    ref_dir.mkdir()
    (ref_dir / "board.kicad_pcb").write_text(
        "(kicad_pcb (version 20260101)\n"
        '  (net 0 "")\n'
        '  (net 1 "GND")\n'
        '  (footprint "R:R_0603" (layer "F.Cu") (at 100 85)\n'
        '    (property "Reference" "R4")\n'
        f'    (pad "2" smd rect (at 0 0) (size 1 1) (net 1 "GND") (uuid "{u1}"))\n'
        "  )\n"
        '  (footprint "R:R_0603" (layer "B.Cu") (at 50 45)\n'
        '    (property "Reference" "R2")\n'
        f'    (pad "1" smd rect (at 0 0) (size 1 1) (net 1 "GND") (uuid "{u2}"))\n'
        "  )\n"
        # Footprint at (110.5, 70) rotated +90 deg CCW with local pad at (0, 2) -> board (112.5, 70)
        '  (footprint "Conn:Header" (layer "F.Cu") (at 110.5 70 90)\n'
        '    (property "Reference" "J1")\n'
        f'    (pad "1" thru_hole circle (at 0 2) (size 1.6 1.6) (net 1 "GND") (uuid "{u5}"))\n'
        "  )\n"
        '  (footprint "IC:QFN" (layer "F.Cu") (at 120 75)\n'
        '    (property "Reference" "U1")\n'
        f'    (pad "3" smd rect (at 0 0) (size 0.8 0.8) (net 1 "GND") (uuid "{u3}"))\n'
        "  )\n"
        f'  (segment (start 40.25 30.5) (end 48.25 30.5) (width 0.25) (layer "F.Cu") (net 1) (uuid "{u6}"))\n'
        # Copper joining Island 1 (R4, J1, U1, Zone) and Island 2 (R2, Track, Via)
        '  (segment (start 100 85) (end 112.5 70) (width 0.25) (layer "F.Cu") (net 1))\n'
        '  (segment (start 112.5 70) (end 120 75) (width 0.25) (layer "F.Cu") (net 1))\n'
        '  (segment (start 100 85) (end 20 15) (width 0.25) (layer "F.Cu") (net 1))\n'
        '  (segment (start 50 45) (end 60 40) (width 0.25) (layer "B.Cu") (net 1))\n'
        '  (segment (start 48.25 30.5) (end 60 40) (width 0.25) (layer "F.Cu") (net 1))\n'
        f'  (via (at 60.0 40.0) (size 0.8) (drill 0.4) (layers "F.Cu" "B.Cu") (net 1) (uuid "{u4}"))\n'
        f'  (zone (net 1) (net_name "GND") (layer "F.Cu") (uuid "{u7}")\n'
        "    (polygon (pts (xy 15 10) (xy 30 10) (xy 30 25) (xy 15 25)))\n"
        "  )\n"
        ")\n",
        encoding="utf-8",
    )

    # --- Text .rpt format ---
    hdr = (
        "** Drc report for board.kicad_pcb **\n"
        "[unconnected_items]: Missing connection between items\n"
    )
    gold_rpt = (
        hdr
        + "    @(100 mm, 85 mm): Pad 2 [GND] of R4 on F.Cu\n"
        + "    @(50 mm, 45 mm): Pad 1 [GND] of R2 on B.Cu\n"
    )

    def _cmp_rpt(got_txt: str, exp_root: str = "/ref") -> str | None:
        gp = tmp_path / f"drc_{time.time_ns()}.rpt"
        gp.write_text(got_txt, encoding="utf-8")
        return C.compare_file(gold_rpt.encode(), str(gp), "drc.rpt", exp_root, "/run")

    # 1. Endpoint reordering (intact tuples) -> PASSES even without board file
    reordered_rpt = (
        hdr
        + "    @(50 mm, 45 mm): Pad 1 [GND] of R2 on B.Cu\n"
        + "    @(100 mm, 85 mm): Pad 2 [GND] of R4 on F.Cu\n"
    )
    assert _cmp_rpt(reordered_rpt, "/ref") is None
    assert _cmp_rpt(reordered_rpt, str(ref_dir)) is None

    # 2. Legitimate KiCad nondeterministic endpoint selection on same net:
    #    PASSES with trusted board context, FAILS standalone without board proof
    alt_rpt_1 = (
        hdr
        + "    @(112.5000 mm, 70.0000 mm): PTH pad 1 [GND] of J1\n"
        + "    @(40.2500 mm, 30.5000 mm): Track [GND] on F.Cu, length 8.0000 mm\n"
    )
    alt_rpt_2 = (
        hdr
        + "    @(60.0000 mm, 40.0000 mm): Via [GND] on F.Cu - B.Cu\n"
        + "    @(20.0000 mm, 15.0000 mm): Zone [GND] on F.Cu\n"
    )
    assert _cmp_rpt(alt_rpt_1, str(ref_dir)) is None
    assert _cmp_rpt(alt_rpt_2, str(ref_dir)) is None
    assert _cmp_rpt(alt_rpt_1, "/ref") is not None

    # 3. Swapped coords, fabricated (0, 0)/(0, 1), fabricated descriptions, duplicates:
    #    MUST FAIL BOTH standalone AND with board context!
    bad_rpts = [
        # AUD-02 retest probe: swapped coordinates on the exact same pad descriptions
        hdr
        + "    @(50 mm, 45 mm): Pad 2 [GND] of R4 on F.Cu\n"
        + "    @(100 mm, 85 mm): Pad 1 [GND] of R2 on B.Cu\n",
        # AUD-02 retest probe: distinct fabricated coordinates (0, 0) and (0, 1)
        hdr
        + "    @(0 mm, 0 mm): Pad 2 [GND] of R4 on F.Cu\n"
        + "    @(0 mm, 1 mm): Pad 1 [GND] of R2 on B.Cu\n",
        # Origin-only (0, 0) on both pads
        hdr
        + "    @(0 mm, 0 mm): Pad 2 [GND] of R4 on F.Cu\n"
        + "    @(0 mm, 0 mm): Pad 1 [GND] of R2 on B.Cu\n",
        # Original AUD-02 probe: duplicate fictitious item at (0, 0)
        hdr + "    @(0 mm, 0 mm): X [GND]\n" * 2,
        # Fabricated descriptions at distinct non-zero coordinates
        hdr
        + "    @(100 mm, 85 mm): junk [GND]\n"
        + "    @(50 mm, 45 mm): other [GND]\n",
        # Non-existent pad name on real board
        hdr
        + "    @(100 mm, 85 mm): Pad 9 [GND] of FAKE on F.Cu\n"
        + "    @(50 mm, 45 mm): Pad 1 [GND] of R2 on B.Cu\n",
        # Bare keyword missing pad identity / ref / layer
        hdr
        + "    @(100 mm, 85 mm): Pad [GND]\n"
        + "    @(50 mm, 45 mm): Pad 1 [GND] of R2 on B.Cu\n",
        # Coincident non-zero position
        hdr
        + "    @(100 mm, 85 mm): Pad 2 [GND] of R4 on F.Cu\n"
        + "    @(100 mm, 85 mm): Pad 1 [GND] of R2 on B.Cu\n",
        # Exact same real endpoint duplicated twice
        hdr + "    @(100 mm, 85 mm): Pad 2 [GND] of R4 on F.Cu\n" * 2,
    ]
    for bad in bad_rpts:
        assert _cmp_rpt(bad, "/ref") is not None, bad
        assert _cmp_rpt(bad, str(ref_dir)) is not None, bad

    # --- JSON format ---
    def _drc_json(items: list[dict], units: str = "mm") -> dict:
        return {
            "$schema": "https://schemas.kicad.org/drc.v1.json",
            "coordinate_units": units,
            "source": "board.kicad_pcb",
            "violations": [],
            "unconnected_items": [
                {
                    "type": "unconnected_items",
                    "description": "Missing connection between items",
                    "severity": "error",
                    "items": items,
                }
            ],
        }

    gold_items = [
        {
            "description": "Pad 2 [GND] of R4 on F.Cu",
            "pos": {"x": 100.0, "y": 85.0},
            "uuid": u1,
        },
        {
            "description": "Pad 1 [GND] of R2 on B.Cu",
            "pos": {"x": 50.0, "y": 45.0},
            "uuid": u2,
        },
    ]

    def _cmp_json(
        items: list[dict], exp_root: str = "/ref", *, units: str = "mm"
    ) -> str | None:
        exp_items = gold_items
        if units == "mils":
            exp_items = [
                {
                    **it,
                    "pos": {
                        "x": round(it["pos"]["x"] / 0.0254, 4),
                        "y": round(it["pos"]["y"] / 0.0254, 4),
                    },
                }
                for it in gold_items
            ]
        gp = tmp_path / f"drc_{time.time_ns()}.json"
        gp.write_text(
            json.dumps(_drc_json(items, units=units), indent=2), encoding="utf-8"
        )
        return C.compare_file(
            json.dumps(_drc_json(exp_items, units=units), indent=2).encode(),
            str(gp),
            "drc.json",
            exp_root,
            "/run",
        )

    # 1. Endpoint reordering (intact tuples) -> PASSES standalone and with board
    assert _cmp_json(gold_items[::-1], "/ref") is None
    assert _cmp_json(gold_items[::-1], str(ref_dir)) is None

    # 2. Legitimate alternative real items on the same net (mm & mils):
    #    PASSES with trusted board context, FAILS standalone without board proof
    alt_json_items = [
        {
            "description": "SMD pad 3 [GND] of U1",
            "pos": {"x": 120.0, "y": 75.0},
            "uuid": u3,
        },
        {
            "description": "Through via [GND] on F.Cu - B.Cu",
            "pos": {"x": 60.0, "y": 40.0},
            "uuid": u4,
        },
    ]
    assert _cmp_json(alt_json_items, str(ref_dir)) is None
    assert _cmp_json(alt_json_items, "/ref") is not None
    alt_json_mils = [
        {
            **it,
            "pos": {
                "x": round(it["pos"]["x"] / 0.0254, 4),
                "y": round(it["pos"]["y"] / 0.0254, 4),
            },
        }
        for it in alt_json_items
    ]
    assert _cmp_json(alt_json_mils, str(ref_dir), units="mils") is None

    # 3. Swapped coords, fabricated (0, 0)/(0, 1), fabricated descriptions, duplicate UUIDs:
    #    MUST FAIL BOTH standalone AND with board context!
    bad_json_items = [
        # AUD-02 retest probe: swapped coordinates with original UUIDs
        [
            {
                "description": "Pad 2 [GND] of R4 on F.Cu",
                "pos": {"x": 50.0, "y": 45.0},
                "uuid": u1,
            },
            {
                "description": "Pad 1 [GND] of R2 on B.Cu",
                "pos": {"x": 100.0, "y": 85.0},
                "uuid": u2,
            },
        ],
        # Swapped coordinates even with fresh UUIDs
        [
            {
                "description": "Pad 2 [GND] of R4 on F.Cu",
                "pos": {"x": 50.0, "y": 45.0},
                "uuid": u3,
            },
            {
                "description": "Pad 1 [GND] of R2 on B.Cu",
                "pos": {"x": 100.0, "y": 85.0},
                "uuid": u4,
            },
        ],
        # AUD-02 retest probe: fabricated distinct coordinates (0, 0) and (0, 1)
        [
            {
                "description": "Pad 2 [GND] of R4 on F.Cu",
                "pos": {"x": 0.0, "y": 0.0},
                "uuid": u1,
            },
            {
                "description": "Pad 1 [GND] of R2 on B.Cu",
                "pos": {"x": 0.0, "y": 1.0},
                "uuid": u2,
            },
        ],
        # Fabricated distinct coordinates (0, 0) and (0, 1) with fresh UUIDs
        [
            {
                "description": "Pad 2 [GND] of R4 on F.Cu",
                "pos": {"x": 0.0, "y": 0.0},
                "uuid": u3,
            },
            {
                "description": "Pad 1 [GND] of R2 on B.Cu",
                "pos": {"x": 0.0, "y": 1.0},
                "uuid": u4,
            },
        ],
        # Original AUD-02 JSON probe: junk [GND] at (0, 0)
        [
            {"description": "junk [GND]", "pos": {"x": 0.0, "y": 0.0}, "uuid": u3},
            {"description": "junk [GND]", "pos": {"x": 0.0, "y": 0.0}, "uuid": u4},
        ],
        # Fabricated descriptions at valid distinct coordinates
        [
            {"description": "junk [GND]", "pos": {"x": 100.0, "y": 85.0}, "uuid": u3},
            {
                "description": "Pad 1 [GND] of R2 on B.Cu",
                "pos": {"x": 50.0, "y": 45.0},
                "uuid": u4,
            },
        ],
        # Real-looking descriptions but both at (0, 0)
        [
            {
                "description": "Pad 2 [GND] of R4 on F.Cu",
                "pos": {"x": 0.0, "y": 0.0},
                "uuid": u3,
            },
            {
                "description": "Pad 1 [GND] of R2 on B.Cu",
                "pos": {"x": 0.0, "y": 0.0},
                "uuid": u4,
            },
        ],
        # Real-looking descriptions at coincident non-zero position
        [
            {
                "description": "Pad 2 [GND] of R4 on F.Cu",
                "pos": {"x": 100.0, "y": 85.0},
                "uuid": u3,
            },
            {
                "description": "Pad 1 [GND] of R2 on B.Cu",
                "pos": {"x": 100.0, "y": 85.0},
                "uuid": u4,
            },
        ],
        # Duplicate non-nil UUID across distinct items/positions
        [
            {
                "description": "Pad 2 [GND] of R4 on F.Cu",
                "pos": {"x": 100.0, "y": 85.0},
                "uuid": u3,
            },
            {
                "description": "Pad 1 [GND] of R2 on B.Cu",
                "pos": {"x": 50.0, "y": 45.0},
                "uuid": u3,
            },
        ],
        # Duplicate (pos, description) even with distinct UUIDs
        [
            {
                "description": "Pad 2 [GND] of R4 on F.Cu",
                "pos": {"x": 100.0, "y": 85.0},
                "uuid": u3,
            },
            {
                "description": "Pad 2 [GND] of R4 on F.Cu",
                "pos": {"x": 100.0, "y": 85.0},
                "uuid": u4,
            },
        ],
    ]
    for bad in bad_json_items:
        assert _cmp_json(bad, "/ref") is not None, bad
        assert _cmp_json(bad, str(ref_dir)) is not None, bad

    # 4. End-to-end recorded.check() loads trusted rec.input board (never run.root)
    board_bytes = (ref_dir / "board.kicad_pcb").read_bytes()
    rec_dir = tmp_path / "rec_test"
    rec_dir.mkdir()
    rec, files_dir = _make_record(rec_dir, ["pcb", "drc"])

    def _store_blob(data: bytes) -> str:
        h = hashlib.sha256(data).hexdigest()
        bp = files_dir / h[:2] / f"{h}.gz"
        bp.parent.mkdir(parents=True, exist_ok=True)
        bp.write_bytes(gzip.compress(data))
        return h

    board_h = _store_blob(board_bytes)
    rpt_h = _store_blob(gold_rpt.encode())
    rec.input = {"board.kicad_pcb": board_h}
    rec.output = {"drc.rpt": rpt_h}
    rec.checks = rec.check_names()

    def _run_check(cand_rpt: str, *, poison_board: bytes | None = None) -> dict:
        run_root = tmp_path / f"run_{time.time_ns()}"
        run_root.mkdir()
        (run_root / "board.kicad_pcb").write_bytes(
            board_bytes if poison_board is None else poison_board
        )
        (run_root / "drc.rpt").write_text(cand_rpt, encoding="utf-8")
        fake_run = types.SimpleNamespace(
            rec=rec,
            root=str(run_root),
            home=str(run_root / "home"),
            rc=0,
            out=b"",
            err=b"",
            timed_out=False,
            out_truncated=False,
            err_truncated=False,
            fs_error=None,
            after={"board.kicad_pcb": board_h, "drc.rpt": "cand"},
            written=lambda: {"drc.rpt": "cand"},
            removed=list,
        )
        return R.check(fake_run)

    # Legitimate alternative real pad/track from rec.input -> PASSES
    assert _run_check(alt_rpt_1)["file drc.rpt"] is None
    # Swapped coords -> FAILS even with rec.input board
    assert _run_check(bad_rpts[0])["file drc.rpt"] is not None
    # Forging run.root/board.kicad_pcb to move R4 to (0,0) CANNOT poison rec.input context
    poisoned = board_bytes.replace(b"(at 100 85)", b"(at 0 0)").replace(
        b"(at 50 45)", b"(at 0 1)"
    )
    assert _run_check(bad_rpts[1], poison_board=poisoned)["file drc.rpt"] is not None


def test_drc_unconnected_items_enforce_source_board_and_copper_connectivity(
    tmp_path: Path,
):
    """AUD-02 connectivity tightening: on a board where R10 and R20 are joined by an F.Cu
    segment and R50 is isolated, replacing expected R20-R50 with R10-R50 passes (same
    disconnected copper islands), whereas replacing R20-R50 with R10-R20 (already connected)
    fails in BOTH .rpt and .json (and via recorded.check). Also verifies source-board
    isolation when multiple boards exist."""
    u10 = "10101010-1010-4010-8010-101010101010"
    u20 = "20202020-2020-4020-8020-202020202020"
    u50 = "50505050-5050-4050-8050-505050505050"
    u99 = "99999999-9999-4099-8099-999999999999"

    board_txt = (
        '(kicad_pcb (version 20240108) (net 1 "GND")\n'
        '  (footprint "R:R" (layer "F.Cu") (at 10 10)\n'
        '    (property "Reference" "R10")\n'
        f'    (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net 1 "GND") (uuid "{u10}"))\n'
        "  )\n"
        '  (footprint "R:R" (layer "F.Cu") (at 20 10)\n'
        '    (property "Reference" "R20")\n'
        f'    (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net 1 "GND") (uuid "{u20}"))\n'
        "  )\n"
        '  (footprint "R:R" (layer "F.Cu") (at 50 10)\n'
        '    (property "Reference" "R50")\n'
        f'    (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net 1 "GND") (uuid "{u50}"))\n'
        "  )\n"
        '  (segment (start 10 10) (end 20 10) (width 0.25) (layer "F.Cu") (net 1))\n'
        ")\n"
    )
    other_board_txt = (
        '(kicad_pcb (version 20240108) (net 1 "GND")\n'
        '  (footprint "R:R" (layer "F.Cu") (at 99 10)\n'
        '    (property "Reference" "R99")\n'
        f'    (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net 1 "GND") (uuid "{u99}"))\n'
        "  )\n"
        ")\n"
    )

    ref_dir = tmp_path / "proj"
    ref_dir.mkdir()
    (ref_dir / "board.kicad_pcb").write_text(board_txt, encoding="utf-8")
    (ref_dir / "other.kicad_pcb").write_text(other_board_txt, encoding="utf-8")

    def _rpt(x1: int, x2: int) -> str:
        return (
            "** Drc report for board.kicad_pcb **\n"
            "[unconnected_items]: Missing connection between items\n"
            f"    @({x1} mm, 10 mm): Pad 1 [GND] of R{x1} on F.Cu\n"
            f"    @({x2} mm, 10 mm): Pad 1 [GND] of R{x2} on F.Cu\n"
        )

    uid_by_x = {10: u10, 20: u20, 50: u50, 99: u99}

    def _drc_json(x1: int, x2: int) -> str:
        return json.dumps(
            {
                "$schema": "https://schemas.kicad.org/drc.v1.json",
                "coordinate_units": "mm",
                "source": "board.kicad_pcb",
                "violations": [],
                "unconnected_items": [
                    {
                        "type": "unconnected_items",
                        "description": "Missing connection between items",
                        "severity": "error",
                        "items": [
                            {
                                "description": f"Pad 1 [GND] of R{x} on F.Cu",
                                "pos": {"x": float(x), "y": 10.0},
                                "uuid": uid_by_x[x],
                            }
                            for x in (x1, x2)
                        ],
                    }
                ],
            },
            indent=2,
        )

    # 1. Text .rpt: R10-R50 PASSES, R10-R20 (connected!) and R99-R50 (wrong board!) FAIL
    exp_rpt = _rpt(20, 50).encode()
    for pair, want_pass in (
        ((10, 50), True),
        ((50, 10), True),
        ((10, 20), False),
        ((20, 10), False),
        ((99, 50), False),
    ):
        gp = tmp_path / f"cand_{pair[0]}_{pair[1]}.rpt"
        gp.write_text(_rpt(*pair), encoding="utf-8")
        res = C.compare_file(exp_rpt, str(gp), "drc.rpt", str(ref_dir), "/run")
        assert (res is None) == want_pass, (pair, res)

    # 2. JSON: R10-R50 PASSES, R10-R20 (connected!) and R99-R50 (wrong board!) FAIL
    exp_json = _drc_json(20, 50).encode()
    for pair, want_pass in (
        ((10, 50), True),
        ((50, 10), True),
        ((10, 20), False),
        ((20, 10), False),
        ((99, 50), False),
    ):
        gp = tmp_path / f"cand_{pair[0]}_{pair[1]}.json"
        gp.write_text(_drc_json(*pair), encoding="utf-8")
        res = C.compare_file(exp_json, str(gp), "drc.json", str(ref_dir), "/run")
        assert (res is None) == want_pass, (pair, res)

    # 3. End-to-end recorded.check() enforces connectivity too
    rec_dir = tmp_path / "rec_conn"
    rec_dir.mkdir()
    rec, files_dir = _make_record(rec_dir, ["pcb", "drc"])

    def _store(data: bytes) -> str:
        h = hashlib.sha256(data).hexdigest()
        bp = files_dir / h[:2] / f"{h}.gz"
        bp.parent.mkdir(parents=True, exist_ok=True)
        bp.write_bytes(gzip.compress(data))
        return h

    bh = _store(board_txt.encode())
    rh = _store(exp_rpt)
    jh = _store(exp_json)
    rec.input = {"board.kicad_pcb": bh}
    rec.output = {"drc.rpt": rh, "drc.json": jh}
    rec.checks = rec.check_names()

    for pair, want_pass in (((10, 50), True), ((10, 20), False)):
        run_root = tmp_path / f"run_conn_{pair[0]}_{pair[1]}"
        run_root.mkdir()
        (run_root / "drc.rpt").write_text(_rpt(*pair), encoding="utf-8")
        (run_root / "drc.json").write_text(_drc_json(*pair), encoding="utf-8")
        fake_run = types.SimpleNamespace(
            rec=rec,
            root=str(run_root),
            home=str(run_root / "home"),
            rc=0,
            out=b"",
            err=b"",
            timed_out=False,
            out_truncated=False,
            err_truncated=False,
            fs_error=None,
            after={"board.kicad_pcb": bh, "drc.rpt": "1", "drc.json": "2"},
            written=lambda: {"drc.rpt": "1", "drc.json": "2"},
            removed=list,
        )
        res = R.check(fake_run)
        assert (res["file drc.rpt"] is None) == want_pass, (pair, res)
        assert (res["file drc.json"] is None) == want_pass, (pair, res)

    # 4. Layer separation: F.Cu segment does NOT connect F.Cu pad R10 to B.Cu pad R20 without a via
    layered_dir = tmp_path / "layered"
    layered_dir.mkdir()
    (layered_dir / "board.kicad_pcb").write_text(
        '(kicad_pcb (version 20240108) (net 1 "GND")\n'
        '  (footprint "R:R" (layer "F.Cu") (at 10 10)\n'
        '    (property "Reference" "R10")\n'
        f'    (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net 1 "GND") (uuid "{u10}"))\n'
        "  )\n"
        '  (footprint "R:R" (layer "B.Cu") (at 20 10)\n'
        '    (property "Reference" "R20")\n'
        f'    (pad "1" smd rect (at 0 0) (size 1 1) (layers "B.Cu") (net 1 "GND") (uuid "{u20}"))\n'
        "  )\n"
        '  (footprint "R:R" (layer "F.Cu") (at 50 10)\n'
        '    (property "Reference" "R50")\n'
        f'    (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net 1 "GND") (uuid "{u50}"))\n'
        "  )\n"
        '  (segment (start 10 10) (end 20 10) (width 0.25) (layer "F.Cu") (net 1))\n'
        ")\n",
        encoding="utf-8",
    )
    # R10 and R20 are NOT connected (different copper layers, no via!), so R10-R50 is a DIFFERENT
    # component pair from R20-R50 and MUST FAIL
    gp_layer = tmp_path / "cand_layer.rpt"
    gp_layer.write_text(_rpt(10, 50), encoding="utf-8")
    assert (
        C.compare_file(exp_rpt, str(gp_layer), "drc.rpt", str(layered_dir), "/run")
        is not None
    )

    # 5. Oriented rectangular / oval / roundrect pad geometry:
    #    1 x 3 mm pads at x=10, 20, 22 have a 1 mm horizontal air gap between R20 and R22
    #    (half-diagonal 1.581 mm must NOT falsely merge them!). Segment joins R10-R20, so
    #    expected R20-R22 MUST accept R10-R22 and REJECT R20-R10 in BOTH .rpt and .json!
    u22 = "22222222-2222-4022-8022-222222222222"
    uid_rect = {10: u10, 20: u20, 22: u22}

    def _rect_json(x1: int, x2: int) -> str:
        return json.dumps(
            {
                "$schema": "https://schemas.kicad.org/drc.v1.json",
                "coordinate_units": "mm",
                "source": "board.kicad_pcb",
                "violations": [],
                "unconnected_items": [
                    {
                        "type": "unconnected_items",
                        "description": "Missing connection between items",
                        "severity": "error",
                        "items": [
                            {
                                "description": f"Pad 1 [GND] of R{x} on F.Cu",
                                "pos": {"x": float(x), "y": 10.0},
                                "uuid": uid_rect[x],
                            }
                            for x in (x1, x2)
                        ],
                    }
                ],
            },
            indent=2,
        )

    for label, shape, sx, sy, prot in (
        ("rect_1x3", "rect", 1, 3, 0),
        ("oval_1x3", "oval", 1, 3, 0),
        ("roundrect_1x3", "roundrect", 1, 3, 0),
        ("rect_3x1_rot90", "rect", 3, 1, 90),
    ):
        rdir = tmp_path / f"pad_geom_{label}"
        rdir.mkdir()
        (rdir / "board.kicad_pcb").write_text(
            '(kicad_pcb (version 20240108) (net 1 "GND")\n'
            + "".join(
                f'  (footprint "R:R" (layer "F.Cu") (at {x} 10)\n'
                f'    (property "Reference" "R{x}")\n'
                f'    (pad "1" smd {shape} (at 0 0 {prot}) (size {sx} {sy}) (layers "F.Cu") (net 1 "GND") (uuid "{uid_rect[x]}"))\n'
                "  )\n"
                for x in (10, 20, 22)
            )
            + '  (segment (start 10 10) (end 20 10) (width 0.25) (layer "F.Cu") (net 1))\n'
            ")\n",
            encoding="utf-8",
        )
        exp_r_rpt = _rpt(20, 22).encode()
        exp_r_json = _rect_json(20, 22).encode()

        # R10-R22 (valid alternative on same disconnected islands) -> PASSES in both formats
        p_ok_rpt = tmp_path / f"ok_{label}.rpt"
        p_ok_rpt.write_text(_rpt(10, 22), encoding="utf-8")
        assert (
            C.compare_file(exp_r_rpt, str(p_ok_rpt), "drc.rpt", str(rdir), "/run")
            is None
        )
        p_ok_json = tmp_path / f"ok_{label}.json"
        p_ok_json.write_text(_rect_json(10, 22), encoding="utf-8")
        assert (
            C.compare_file(exp_r_json, str(p_ok_json), "drc.json", str(rdir), "/run")
            is None
        )

        # R20-R10 (already connected by segment!) -> MUST FAIL in both formats
        p_bad_rpt = tmp_path / f"bad_{label}.rpt"
        p_bad_rpt.write_text(_rpt(20, 10), encoding="utf-8")
        assert (
            C.compare_file(exp_r_rpt, str(p_bad_rpt), "drc.rpt", str(rdir), "/run")
            is not None
        )
        p_bad_json = tmp_path / f"bad_{label}.json"
        p_bad_json.write_text(_rect_json(20, 10), encoding="utf-8")
        assert (
            C.compare_file(exp_r_json, str(p_bad_json), "drc.json", str(rdir), "/run")
            is not None
        )

    # 6. Even if an unfilled zone outline spans both R20 and R22, retrying without unfilled
    #    zones still rejects already-connected R20-R10 while accepting R10-R22.
    zdir = tmp_path / "unfilled_zone_fallback"
    zdir.mkdir()
    (zdir / "board.kicad_pcb").write_text(
        '(kicad_pcb (version 20240108) (net 1 "GND")\n'
        + "".join(
            f'  (footprint "R:R" (layer "F.Cu") (at {x} 10)\n'
            f'    (property "Reference" "R{x}")\n'
            f'    (pad "1" smd rect (at 0 0) (size 1 3) (layers "F.Cu") (net 1 "GND") (uuid "{uid_rect[x]}"))\n'
            "  )\n"
            for x in (10, 20, 22)
        )
        + '  (segment (start 10 10) (end 20 10) (width 0.25) (layer "F.Cu") (net 1))\n'
        + '  (zone (net 1) (net_name "GND") (layer "F.Cu")\n'
        + "    (polygon (pts (xy 5 5) (xy 30 5) (xy 30 15) (xy 5 15)))\n"
        + "  )\n"
        ")\n",
        encoding="utf-8",
    )
    p_z_ok = tmp_path / "z_ok.rpt"
    p_z_ok.write_text(_rpt(10, 22), encoding="utf-8")
    assert (
        C.compare_file(_rpt(20, 22).encode(), str(p_z_ok), "drc.rpt", str(zdir), "/run")
        is None
    )
    p_z_bad = tmp_path / "z_bad.rpt"
    p_z_bad.write_text(_rpt(20, 10), encoding="utf-8")
    assert (
        C.compare_file(
            _rpt(20, 22).encode(), str(p_z_bad), "drc.rpt", str(zdir), "/run"
        )
        is not None
    )


def test_glb_enforces_4byte_alignment_and_chunk_padding():
    """AUD-03: GLB parser must enforce 4-byte alignment on header total length, every chunk
    start & length, space (0x20) padding on JSON chunks, and NUL (0x00) padding on BIN chunks."""
    base_json = json.dumps(
        {
            "asset": {"version": "2.0"},
            "scene": 0,
            "scenes": [{"nodes": [0]}],
            "nodes": [{"mesh": 0}],
            "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
            "buffers": [{"byteLength": 36}],
            "bufferViews": [{"buffer": 0, "byteLength": 36}],
            "accessors": [
                {
                    "bufferView": 0,
                    "componentType": 5126,
                    "count": 3,
                    "type": "VEC3",
                    "min": [0, 0, 0],
                    "max": [1, 1, 0],
                }
            ],
        }
    ).encode("utf-8")
    pad_len = -len(base_json) % 4
    valid_json = base_json + (b" " * pad_len)
    valid_bin = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0)

    def _pack(chunks: list[tuple[bytes, bytes]]) -> bytes:
        body = b"".join(struct.pack("<I4s", len(c), k) + c for k, c in chunks)
        return b"glTF" + struct.pack("<II", 2, 12 + len(body)) + body

    good = _pack([(b"JSON", valid_json), (b"BIN\0", valid_bin)])
    assert M.compare_glb(good, good) is None

    # 1. Exact AUD-03 probe: 1 extra space in JSON shifts BIN chunk off alignment (total % 4 != 0)
    unaligned_total = _pack([(b"JSON", valid_json + b" "), (b"BIN\0", valid_bin)])
    assert len(unaligned_total) % 4 != 0
    assert M.compare_glb(good, unaligned_total) is not None

    # 2. Correct 4-byte-aligned overall length, but misaligned BIN chunk start & unaligned chunk lengths
    misaligned_bin_aligned_total = _pack(
        [(b"JSON", valid_json + b" "), (b"BIN\0", valid_bin + b"\x00\x00\x00")]
    )
    assert len(misaligned_bin_aligned_total) % 4 == 0
    assert M.compare_glb(good, misaligned_bin_aligned_total) is not None

    # 3. JSON chunk padded with NUL (0x00) or tab (\t) instead of space (0x20) MUST FAIL
    #    Use a JSON payload whose length is 4k+3 so 1 padding byte is required.
    unpadded = b'{"asset":{"version":"2.0"}}'  # len == 27 -> needs 1 pad byte
    assert len(unpadded) % 4 == 3
    good_small = _pack([(b"JSON", unpadded + b" ")])
    assert M.compare_glb(good_small, good_small) is None
    for bad_pad in (b"\x00", b"\t", b"\n"):
        bad_json_pad = _pack([(b"JSON", unpadded + bad_pad)])
        assert M.compare_glb(good_small, bad_json_pad) is not None, bad_pad

    # 4. BIN chunk trailing padding must be NUL (0x00), not space/garbage, and < 4 bytes
    js_buf2 = json.dumps(
        {"asset": {"version": "2.0"}, "buffers": [{"byteLength": 2}]}
    ).encode()
    js_buf2 += b" " * (-len(js_buf2) % 4)
    good_bin_pad = _pack([(b"JSON", js_buf2), (b"BIN\0", b"\x01\x02\x00\x00")])
    assert M.compare_glb(good_bin_pad, good_bin_pad) is None
    bad_bin_pad = _pack([(b"JSON", js_buf2), (b"BIN\0", b"\x01\x02  ")])
    assert M.compare_glb(good_bin_pad, bad_bin_pad) is not None
    overpadded_bin = _pack(
        [(b"JSON", js_buf2), (b"BIN\0", b"\x01\x02\x00\x00\x00\x00\x00\x00")]
    )
    with pytest.raises(ValueError):
        M._glb(overpadded_bin)


def test_vrml_requires_complete_v2_utf8_header_on_line_1(tmp_path: Path):
    """AUD-04: VRML 2.0 comparison must require exact `#VRML V2.0 utf8` on line 1 (with
    optional trailing whitespace/comment) before stripping comments and tokenizing geometry."""
    body = "Shape { geometry Box { size 1 2 3 } }\n"
    valid = "#VRML V2.0 utf8\n" + body

    # Valid headers: exact, trailing whitespace, trailing comment, CRLF, UTF-8 BOM
    for ok_hdr in (
        "#VRML V2.0 utf8\n",
        "#VRML V2.0 utf8   \n",
        "#VRML V2.0 utf8 # KiCad VRML export\n",
        "#VRML V2.0 utf8\r\n",
        "\ufeff#VRML V2.0 utf8\n",
    ):
        assert M.compare_vrml(valid, ok_hdr + body) is None, ok_hdr

    # Invalid headers: utf16, missing utf8, wrong encoding, leading blank/space, utf8 on line 2
    for bad_hdr in (
        "#VRML V2.0 utf16\n",
        "#VRML V2.0\n",
        "#VRML V2.0 \n",
        "#VRML V2.0 ascii\n",
        "#VRML V2.0 UTF8\n",
        "#VRML V2.0 utf80\n",
        "\n#VRML V2.0 utf8\n",
        " #VRML V2.0 utf8\n",
        "#VRML V2.0\nutf8\n",
    ):
        got = bad_hdr + body
        assert M.compare_vrml(valid, got) is not None, bad_hdr
        p = tmp_path / f"bad_{time.time_ns()}.wrl"
        p.write_text(got, encoding="utf-8")
        assert (
            C.compare_file(valid.encode(), str(p), "out.wrl", "/ref", "/run")
            is not None
        )


def test_solder_mask_bridge_requires_same_aperture_region_and_uuid_binding(
    tmp_path: Path,
):
    """AUD-09 & AUD-10: solder_mask_bridge alternatives must participate in the SAME
    connected solder-mask aperture region on the reported side (never unrelated pads 70 mm
    apart), and swapping UUIDs on unchanged (pos, desc) DRC JSON items must fail."""
    u1 = "11111111-1111-4111-8111-111111111111"
    u2 = "22222222-2222-4222-8222-222222222222"
    u3 = "33333333-3333-4333-8333-333333333333"
    u4 = "44444444-4444-4444-8444-444444444444"
    u5 = "55555555-5555-4555-8555-555555555555"

    # R1 (x=10), R5 (x=10.5), R2 (x=11) all share one connected F.Mask aperture (0.9x1.0
    # pads + 0.1 mm pad_to_mask_clearance); R3 (x=150) and R4 (x=220) are 70 mm apart.
    board = (
        "(kicad_pcb (setup (pad_to_mask_clearance 0.1))\n"
        '  (net 1 "N1") (net 2 "N2") (net 3 "N3") (net 4 "N4") (net 5 "N5")\n'
        '  (footprint "A" (layer "F.Cu") (at 10 10) (property "Reference" "R1")\n'
        f'    (pad "1" smd rect (at 0 0) (size 0.9 1) (layers "F.Cu" "F.Mask") (net 1 "N1") (uuid "{u1}")))\n'
        '  (footprint "A" (layer "F.Cu") (at 11 10) (property "Reference" "R2")\n'
        f'    (pad "1" smd rect (at 0 0) (size 0.9 1) (layers "F.Cu" "F.Mask") (net 2 "N2") (uuid "{u2}")))\n'
        '  (footprint "A" (layer "F.Cu") (at 150 10) (property "Reference" "R3")\n'
        f'    (pad "1" smd rect (at 0 0) (size 0.9 1) (layers "F.Cu" "F.Mask") (net 3 "N3") (uuid "{u3}")))\n'
        '  (footprint "A" (layer "F.Cu") (at 220 10) (property "Reference" "R4")\n'
        f'    (pad "1" smd rect (at 0 0) (size 0.9 1) (layers "F.Cu" "F.Mask") (net 4 "N4") (uuid "{u4}")))\n'
        '  (footprint "A" (layer "F.Cu") (at 10.5 10) (property "Reference" "R5")\n'
        f'    (pad "1" smd rect (at 0 0) (size 0.9 1) (layers "F.Cu" "F.Mask") (net 5 "N5") (uuid "{u5}")))\n'
        ")\n"
    )
    ctx = N.build_report_context([("a.kicad_pcb", board)])
    assert ctx is not None

    pads = {
        "R1": (10.0, "N1", u1),
        "R2": (11.0, "N2", u2),
        "R3": (150.0, "N3", u3),
        "R4": (220.0, "N4", u4),
        "R5": (10.5, "N5", u5),
    }

    def _rpt(a: str, b: str) -> str:
        xa, na, _ = pads[a]
        xb, nb, _ = pads[b]
        return (
            "** Drc report for a.kicad_pcb **\n"
            "[solder_mask_bridge]: Front solder mask aperture bridges items with different nets\n"
            "    ; error\n"
            f"    @({xa} mm, 10 mm): Pad 1 [{na}] of {a} on F.Cu\n"
            f"    @({xb} mm, 10 mm): Pad 1 [{nb}] of {b} on F.Cu\n"
        )

    def _js(a: str, b: str, *, swap_uuids: bool = False) -> str:
        xa, na, ua = pads[a]
        xb, nb, ub = pads[b]
        if swap_uuids:
            ua, ub = ub, ua
        return json.dumps(
            {
                "$schema": "https://schemas.kicad.org/drc.v1.json",
                "coordinate_units": "mm",
                "source": "a.kicad_pcb",
                "violations": [
                    {
                        "type": "solder_mask_bridge",
                        "description": "Front solder mask aperture bridges items with different nets",
                        "severity": "error",
                        "items": [
                            {
                                "description": f"Pad 1 [{na}] of {a} on F.Cu",
                                "pos": {"x": xa, "y": 10.0},
                                "uuid": ua,
                            },
                            {
                                "description": f"Pad 1 [{nb}] of {b} on F.Cu",
                                "pos": {"x": xb, "y": 10.0},
                                "uuid": ub,
                            },
                        ],
                    }
                ],
                "unconnected_items": [],
            },
            indent=2,
        )

    exp_rpt = _rpt("R1", "R2").encode()
    exp_js = _js("R1", "R2").encode()

    # 1. Legitimate alternative within the SAME connected mask aperture (R1 + R5) -> PASSES
    for ext, exp_b, got_s in (
        ("rpt", exp_rpt, _rpt("R1", "R5")),
        ("json", exp_js, _js("R1", "R5")),
    ):
        p = tmp_path / f"bridge_ok.{ext}"
        p.write_text(got_s, encoding="utf-8")
        assert (
            C.compare_file(
                exp_b,
                str(p),
                f"a.{ext}",
                "/ref",
                "/got",
                report_context_loader=lambda: ctx,
            )
            is None
        )

    # 2. Unrelated pads 70 mm apart (R3 + R4) or one outside aperture (R1 + R3) -> MUST FAIL
    for pair in (("R3", "R4"), ("R1", "R3")):
        for ext, exp_b, got_s in (
            ("rpt", exp_rpt, _rpt(*pair)),
            ("json", exp_js, _js(*pair)),
        ):
            p = tmp_path / f"bridge_bad_{pair[0]}_{pair[1]}.{ext}"
            p.write_text(got_s, encoding="utf-8")
            assert (
                C.compare_file(
                    exp_b,
                    str(p),
                    f"a.{ext}",
                    "/ref",
                    "/got",
                    report_context_loader=lambda: ctx,
                )
                is not None
            ), (ext, pair)

    # 3. AUD-10: Swapping ONLY the two pad UUIDs on unchanged (pos, desc) -> MUST FAIL
    p_swap = tmp_path / "bridge_swap_uuid.json"
    p_swap.write_text(_js("R1", "R2", swap_uuids=True), encoding="utf-8")
    assert (
        C.compare_file(
            exp_js,
            str(p_swap),
            "a.json",
            "/ref",
            "/got",
            report_context_loader=lambda: ctx,
        )
        is not None
    )


def test_roundrect_diagonal_gap_uses_full_short_side_ratio(tmp_path: Path):
    """AUD-07: KiCad roundrect corner radius is min(sx, sy) * rratio (NOT min(hx, hy) * rratio).
    Two 2 mm square roundrect pads at (20, 10) and (21.8, 11.8) with rratio=0.25 have a
    0.5 mm corner radius and ~0.131 mm diagonal clearance, so they are NOT connected."""
    u10 = "10101010-1010-4010-8010-101010101010"
    u20 = "20202020-2020-4020-8020-202020202020"
    u21 = "21212121-2121-4021-8021-212121212121"

    ref_dir = tmp_path / "rr_proj"
    ref_dir.mkdir()
    (ref_dir / "board.kicad_pcb").write_text(
        '(kicad_pcb (version 20240108) (net 1 "GND")\n'
        '  (footprint "R:R" (layer "F.Cu") (at 10 10) (property "Reference" "R10")\n'
        f'    (pad "1" smd roundrect (at 0 0) (size 2 2) (roundrect_rratio 0.25) (layers "F.Cu") (net 1 "GND") (uuid "{u10}")))\n'
        '  (footprint "R:R" (layer "F.Cu") (at 20 10) (property "Reference" "R20")\n'
        f'    (pad "1" smd roundrect (at 0 0) (size 2 2) (roundrect_rratio 0.25) (layers "F.Cu") (net 1 "GND") (uuid "{u20}")))\n'
        '  (footprint "R:R" (layer "F.Cu") (at 21.8 11.8) (property "Reference" "R21")\n'
        f'    (pad "1" smd roundrect (at 0 0) (size 2 2) (roundrect_rratio 0.25) (layers "F.Cu") (net 1 "GND") (uuid "{u21}")))\n'
        '  (segment (start 10 10) (end 20 10) (width 0.25) (layer "F.Cu") (net 1))\n'
        ")\n",
        encoding="utf-8",
    )
    coords = {
        "R10": (10.0, 10.0, u10),
        "R20": (20.0, 10.0, u20),
        "R21": (21.8, 11.8, u21),
    }

    def _rpt(a: str, b: str) -> str:
        xa, ya, _ = coords[a]
        xb, yb, _ = coords[b]
        return (
            "** Drc report for board.kicad_pcb **\n"
            "[unconnected_items]: Missing connection between items\n"
            f"    @({xa} mm, {ya} mm): Pad 1 [GND] of {a} on F.Cu\n"
            f"    @({xb} mm, {yb} mm): Pad 1 [GND] of {b} on F.Cu\n"
        )

    def _js(a: str, b: str) -> str:
        return json.dumps(
            {
                "$schema": "https://schemas.kicad.org/drc.v1.json",
                "coordinate_units": "mm",
                "source": "board.kicad_pcb",
                "violations": [],
                "unconnected_items": [
                    {
                        "type": "unconnected_items",
                        "description": "Missing connection between items",
                        "severity": "error",
                        "items": [
                            {
                                "description": f"Pad 1 [GND] of {k} on F.Cu",
                                "pos": {"x": coords[k][0], "y": coords[k][1]},
                                "uuid": coords[k][2],
                            }
                            for k in (a, b)
                        ],
                    }
                ],
            },
            indent=2,
        )

    exp_rpt = _rpt("R20", "R21").encode()
    exp_js = _js("R20", "R21").encode()
    for ext, exp_b, ok_s, bad_s in (
        ("rpt", exp_rpt, _rpt("R10", "R21"), _rpt("R20", "R10")),
        ("json", exp_js, _js("R10", "R21"), _js("R20", "R10")),
    ):
        p_ok = tmp_path / f"rr_ok.{ext}"
        p_ok.write_text(ok_s, encoding="utf-8")
        assert (
            C.compare_file(exp_b, str(p_ok), f"drc.{ext}", str(ref_dir), "/run") is None
        )
        p_bad = tmp_path / f"rr_bad.{ext}"
        p_bad.write_text(bad_s, encoding="utf-8")
        assert (
            C.compare_file(exp_b, str(p_bad), f"drc.{ext}", str(ref_dir), "/run")
            is not None
        )


def test_jobset_zip_dispatches_renders_models_3d_pdf_and_glb_dup_keys(tmp_path: Path):
    """QA-02 / missing-23 / AUD-11 / AUD-12: ZIP archives must use the same typed
    comparators as standalone files (PNG renders, binary STL/GLB meshes, 3D PDF before
    flat-plot rasterization, bounded nested archives) and GLB must reject duplicate keys."""
    from PIL import Image

    def _zip_bytes(entries: dict[str, bytes]) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as z:
            for k, v in entries.items():
                z.writestr(k, v)
        return buf.getvalue()

    def _bin_stl(x: float) -> bytes:
        hdr = b"KiCad binary STL".ljust(80, b"\x00")
        tri = struct.pack("<12fH", 0, 0, 1, x, 0, 0, 1, 0, 0, 0, 1, 0, 0)
        return hdr + struct.pack("<I", 1) + tri

    # 1. Re-encoded PNG (different compression level, identical pixels)
    arr = np.full((32, 32, 3), (40, 120, 60), dtype=np.uint8)
    b1, b2 = io.BytesIO(), io.BytesIO()
    Image.fromarray(arr).save(b1, "PNG", compress_level=1)
    Image.fromarray(arr).save(b2, "PNG", compress_level=9)
    png_a, png_b = b1.getvalue(), b2.getvalue()
    assert png_a != png_b

    # 2. Binary STL & GLB with permitted rounding vs large change
    stl_a, stl_close, stl_far = _bin_stl(0.0), _bin_stl(1e-7), _bin_stl(2.0)
    glb_a = _make_glb([0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0])
    glb_close = _make_glb([0.0, 0.0, 0.0, 1.000001, 0.0, 0.0, 0.0, 1.0, 0.0])
    glb_far = _make_glb([0.0, 0.0, 0.0, 2.5, 0.0, 0.0, 0.0, 1.0, 0.0])

    # 3. 3D PDF with changed volatile date (PASS) vs changed/removed 3D payload (FAIL)
    pdf3d_a = _build_3d_pdf(
        creation_date=b"D:20261201120000Z", u3d_payload=b"U3D\x00model-v1"
    )
    pdf3d_date = _build_3d_pdf(
        creation_date=b"D:20261202153000+00'00'", u3d_payload=b"U3D\x00model-v1"
    )
    pdf3d_mutated = _build_3d_pdf(
        creation_date=b"D:20261201120000Z", u3d_payload=b"U3D\x00model-TAMPERED"
    )
    pdf3d_stripped = _build_3d_pdf(creation_date=b"D:20261201120000Z", include_3d=False)

    exp_zip = _zip_bytes(
        {
            "render.png": png_a,
            "board.stl": stl_a,
            "board.glb": glb_a,
            "board_3d.pdf": pdf3d_a,
            "nested.zip": _zip_bytes({"inner.stl": stl_a}),
        }
    )
    ok_zip = _zip_bytes(
        {
            "render.png": png_b,
            "board.stl": stl_close,
            "board.glb": glb_close,
            "board_3d.pdf": pdf3d_date,
            "nested.zip": _zip_bytes({"inner.stl": stl_close}),
        }
    )
    p_ok = tmp_path / "job_ok.zip"
    p_ok.write_bytes(ok_zip)
    assert C.compare_file(exp_zip, str(p_ok), "job.zip", "/ref", "/run") is None

    # Mutated 3D PDF payload, far STL, far GLB, or far nested STL inside ZIP MUST ALL FAIL
    for name, mutated_entries in (
        (
            "bad_3dpdf",
            {
                "render.png": png_a,
                "board.stl": stl_a,
                "board.glb": glb_a,
                "board_3d.pdf": pdf3d_mutated,
                "nested.zip": _zip_bytes({"inner.stl": stl_a}),
            },
        ),
        (
            "stripped_3dpdf",
            {
                "render.png": png_a,
                "board.stl": stl_a,
                "board.glb": glb_a,
                "board_3d.pdf": pdf3d_stripped,
                "nested.zip": _zip_bytes({"inner.stl": stl_a}),
            },
        ),
        (
            "bad_stl",
            {
                "render.png": png_a,
                "board.stl": stl_far,
                "board.glb": glb_a,
                "board_3d.pdf": pdf3d_a,
                "nested.zip": _zip_bytes({"inner.stl": stl_a}),
            },
        ),
        (
            "bad_glb",
            {
                "render.png": png_a,
                "board.stl": stl_a,
                "board.glb": glb_far,
                "board_3d.pdf": pdf3d_a,
                "nested.zip": _zip_bytes({"inner.stl": stl_a}),
            },
        ),
        (
            "bad_nested",
            {
                "render.png": png_a,
                "board.stl": stl_a,
                "board.glb": glb_a,
                "board_3d.pdf": pdf3d_a,
                "nested.zip": _zip_bytes({"inner.stl": stl_far}),
            },
        ),
    ):
        p_bad = tmp_path / f"{name}.zip"
        p_bad.write_bytes(_zip_bytes(mutated_entries))
        assert (
            C.compare_file(exp_zip, str(p_bad), "job.zip", "/ref", "/run") is not None
        ), name

    # AUD-12: Duplicate keys inside GLB JSON (e.g. conflicting scene nodes) MUST FAIL
    dup_json = (
        b'{"asset":{"version":"2.0"},"scene":0,"scenes":[{"nodes":[],"nodes":[0]}]}'
    )
    dup_json += b" " * (-len(dup_json) % 4)
    dup_glb = (
        b"glTF"
        + struct.pack("<III4s", 2, 12 + 8 + len(dup_json), len(dup_json), b"JSON")
        + dup_json
    )
    with pytest.raises(ValueError, match="duplicate"):
        M._glb(dup_glb)


def test_date_normalisation_preserves_alphanumeric_part_numbers(tmp_path: Path):
    """QA-04: Date masking must normalize generated timestamps while preserving alphanumeric
    part numbers / identifiers like ABC1234-56-78 vs ABC9876-54-32."""
    bom_a = "# Generated: 2026-12-24T05:09:23Z\nRef,Value,MPN\nR1,10k,ABC1234-56-78\n"
    bom_same_mpn_diff_ts = (
        "# Generated: 2026-12-25T14:30:00+00:00\nRef,Value,MPN\nR1,10k,ABC1234-56-78\n"
    )
    bom_diff_mpn = (
        "# Generated: 2026-12-24T05:09:23Z\nRef,Value,MPN\nR1,10k,ABC9876-54-32\n"
    )
    bom_alpha_prefix_date = (
        "# Generated: 2026-12-24T05:09:23Z\nRef,Value,MPN\nR1,10k,ABC2026-01-15\n"
    )
    bom_alpha_prefix_date_2 = (
        "# Generated: 2026-12-24T05:09:23Z\nRef,Value,MPN\nR1,10k,ABC2026-02-20\n"
    )

    p_ok = tmp_path / "bom_ok.pos"
    p_ok.write_text(bom_same_mpn_diff_ts, encoding="utf-8")
    assert C.compare_file(bom_a.encode(), str(p_ok), "bom.pos", "/ref", "/run") is None

    p_diff = tmp_path / "bom_diff.csv"
    p_diff.write_text(bom_diff_mpn, encoding="utf-8")
    assert (
        C.compare_file(bom_a.encode(), str(p_diff), "bom.csv", "/ref", "/run")
        is not None
    )

    p_alpha = tmp_path / "bom_alpha2.csv"
    p_alpha.write_text(bom_alpha_prefix_date_2, encoding="utf-8")
    assert (
        C.compare_file(
            bom_alpha_prefix_date.encode(), str(p_alpha), "bom.csv", "/ref", "/run"
        )
        is not None
    )

    # Real bare dates, ctime dates, US dates, PDF dates, and times still normalize cleanly
    assert N.normalise("Date: 2026-01-15 08:30:00", "/r") == "Date: <DATE>"
    assert N.normalise("Day: 2026-01-15", "/r") == "Day: <DAY>"
    assert N.normalise("At: 08:30:00", "/r") == "At: <TIME>"
    assert N.normalise("Thu Dec 24 05:09:23 2026", "/r") == "<CDATE>"
    assert N.normalise("12/24/2026 05:09:23 AM", "/r") == "<USDATE>"
    assert N.normalise("MPN=ABC1234-56-78", "/r") == "MPN=ABC1234-56-78"
    assert N.normalise("ID=1234-56-78", "/r") == "ID=1234-56-78"


def _build_flat_pdf_with_text(
    text: str, *, title: str = "Flat Plot", extra_comment: str = ""
) -> bytes:
    """Build a minimal valid 1-page flat PDF containing `text` in its content stream
    and `title` in `/Info`."""
    content = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET\n".encode("latin-1")
    objs = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        (
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n"
        ),
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        (
            f"5 0 obj\n<< /Length {len(content)} >>\nstream\n".encode("ascii")
            + content
            + b"endstream\nendobj\n"
        ),
        f"6 0 obj\n<< /Title ({title}) >>\nendobj\n".encode("latin-1"),
    ]
    out = bytearray(b"%PDF-1.4\n")
    if extra_comment:
        out += f"% {extra_comment}\n".encode("latin-1")
    offs = [0]
    for obj in objs:
        offs.append(len(out))
        out += obj
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("ascii")
    for off in offs[1:]:
        out += f"{off:010d} 00000 n \n".encode("ascii")
    out += (
        f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R /Info 6 0 R >>\n"
        f"startxref\n{xref}\n%%EOF\n"
    ).encode("ascii")
    return bytes(out)


def test_is_3d_pdf_ignores_string_literals_and_archived_flat_pdf_renders(
    tmp_path: Path, monkeypatch
):
    """QA-08: Ordinary flat PDFs containing literal text like `(See /3D models)` or
    `/Title (See /3D /PRC /U3D)` must NOT be classified as 3D PDFs or raise
    EvaluationError in archived comparisons; real 3D PDFs must still be classified as 3D
    and reject flattened candidates."""
    flat_a = _build_flat_pdf_with_text(
        "See /3D models and /PRC /U3D notes", title="See /3D models"
    )
    flat_b = _build_flat_pdf_with_text(
        "See /3D models and /PRC /U3D notes",
        title="See /3D models",
        extra_comment="re-encoded differing bytes",
    )
    assert flat_a != flat_b
    assert M.is_3d_pdf(flat_a) is False
    assert M.is_3d_pdf(flat_b) is False

    # Real 3D PDF (indirect objects) and inline /Annots 3D dict must both be detected.
    real_3d = _build_3d_pdf(u3d_payload=b"U3D\x00test-model", include_3d=True)
    flattened_3d = _build_3d_pdf(u3d_payload=b"U3D\x00test-model", include_3d=False)
    assert M.is_3d_pdf(real_3d) is True
    assert M.is_3d_pdf(flattened_3d) is False

    # Build ZIP archives for flat PDF re-encoding and 3D PDF vs flattened candidate.
    def _zip_of(members: dict[str, bytes]) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            for name, payload in members.items():
                zf.writestr(name, payload)
        return buf.getvalue()

    render_calls: list[str] = []
    monkeypatch.setattr(REN, "pages", lambda p, k: [np.zeros((16, 16, 3), np.int16)])
    monkeypatch.setattr(
        REN,
        "compare_pages",
        lambda e, g, k: (render_calls.append(k), None)[1],
    )

    # Archived flat PDF containing `(See /3D models)` routes to flat plot comparison, not 3D.
    got_flat_zip = tmp_path / "flat_got.zip"
    got_flat_zip.write_bytes(_zip_of({"sheet.pdf": flat_b}))
    assert (
        C.compare_file(
            _zip_of({"sheet.pdf": flat_a}), str(got_flat_zip), "job.zip", "/r", "/g"
        )
        is None
    )
    assert render_calls == ["pdf"]

    # Archived real 3D PDF against a flattened candidate fails cleanly (no EvaluationError).
    got_3d_flat_zip = tmp_path / "3d_flat_got.zip"
    got_3d_flat_zip.write_bytes(_zip_of({"board.pdf": flattened_3d}))
    err = C.compare_file(
        _zip_of({"board.pdf": real_3d}), str(got_3d_flat_zip), "job.zip", "/r", "/g"
    )
    assert err is not None and "3D" in err


def test_unfilled_mask_shapes_do_not_bridge_distant_pads_on_either_side(tmp_path: Path):
    """AUD-09: Unfilled gr_rect / gr_poly / gr_circle and unsupported shapes on F.Mask or
    B.Mask must NOT bridge distant pads; filled shapes on the matching side may bridge pads
    actually inside the aperture."""

    def _board(cu: str, mask: str, extra: str) -> str:
        pads = "".join(
            f'(footprint "A" (layer "{cu}") (at {x} 10) (property "Reference" "R{i}") '
            f'(pad "1" smd rect (at 0 0) (size 0.9 1) (layers "{cu}" "{mask}") '
            f'(net {1 + i % 2} "{"AB"[i % 2]}")))'
            for i, x in enumerate((10, 11, 150, 220))
        )
        return (
            f'(kicad_pcb (setup (pad_to_mask_clearance 0.1)) (net 1 "A") (net 2 "B") '
            f"{pads} {extra})"
        )

    for side_word, cu, mask in (
        ("Front", "F.Cu", "F.Mask"),
        ("Back", "B.Cu", "B.Mask"),
    ):
        rows = [
            f"    @({x} mm, 10 mm): Pad 1 [{'AB'[i % 2]}] of R{i} on {cu}\n"
            for i, x in enumerate((10, 11, 150, 220))
        ]
        head = (
            "** Drc report for a.kicad_pcb **\n"
            f"[solder_mask_bridge]: {side_word} solder mask aperture bridges items with different nets\n"
            "    ; error\n"
        )
        exp_rpt = (head + "".join(rows[:2])).encode()
        got_path = tmp_path / f"got_{cu}.rpt"
        got_path.write_text(head + "".join(rows[2:]), encoding="utf-8")

        # Unfilled rect (explicit fill no, default omitted fill), unfilled poly, unfilled circle,
        # and unsupported gr_text must ALL reject bridging R0-R1 to R2-R3 (70 mm apart).
        unfilled_extras = (
            f'(gr_rect (start 0 0) (end 230 20) (stroke (width 0.1) (type default)) (fill no) (layer "{mask}"))',
            f'(gr_rect (start 0 0) (end 230 20) (stroke (width 0.1) (type default)) (layer "{mask}"))',
            f'(gr_poly (pts (xy 0 0) (xy 230 0) (xy 230 20) (xy 0 20)) (stroke (width 0.1) (type solid)) (fill none) (layer "{mask}"))',
            f'(gr_circle (center 115 10) (end 235 10) (stroke (width 0.1) (type solid)) (fill no) (layer "{mask}"))',
            f'(gr_text "MASK" (at 115 10) (layer "{mask}"))',
        )
        for extra in unfilled_extras:
            ctx = C.build_report_context([("a.kicad_pcb", _board(cu, mask, extra))])
            err = C.compare_file(
                exp_rpt,
                str(got_path),
                "a.rpt",
                "/ref",
                "/got",
                report_context_loader=lambda c=ctx: c,
            )
            assert err is not None, (
                f"{mask} unfilled/unsupported {extra} wrongly bridged"
            )

        # Filled rect on the matching mask side genuinely merges all 4 pads into one aperture.
        filled_extra = (
            f"(gr_rect (start 0 0) (end 230 20) (stroke (width 0.1) (type default)) "
            f'(fill solid) (layer "{mask}"))'
        )
        ctx_filled = C.build_report_context(
            [("a.kicad_pcb", _board(cu, mask, filled_extra))]
        )
        assert (
            C.compare_file(
                exp_rpt,
                str(got_path),
                "a.rpt",
                "/ref",
                "/got",
                report_context_loader=lambda c=ctx_filled: c,
            )
            is None
        )

        # Filled rect on the OPPOSITE mask side must NOT bridge pads on this side.
        other_mask = "B.Mask" if mask == "F.Mask" else "F.Mask"
        wrong_side_extra = (
            f"(gr_rect (start 0 0) (end 230 20) (stroke (width 0.1) (type default)) "
            f'(fill solid) (layer "{other_mask}"))'
        )
        ctx_wrong_side = C.build_report_context(
            [("a.kicad_pcb", _board(cu, mask, wrong_side_extra))]
        )
        assert (
            C.compare_file(
                exp_rpt,
                str(got_path),
                "a.rpt",
                "/ref",
                "/got",
                report_context_loader=lambda c=ctx_wrong_side: c,
            )
            is not None
        )


def test_creepage_validates_measurements_copper_separation_and_board_uuids(
    tmp_path: Path,
):
    """AUD-13 & AUD-10: Creepage reports must reject impossible/non-violating `actual`
    measurements and distant pad pairs whose 2D copper separation exceeds the reported
    creepage or rule minimum, while accepting bounded jitter and genuinely close alternative
    pairs on the same nets; unchanged JSON items must also reject stealing another known
    board item's UUID."""
    xs = (10, 11, 150, 220, 10, 11)
    ys = (10, 10, 10, 10, 10.8, 10.8)
    nets = (1, 2, 1, 2, 1, 2)
    uids = [f"12345678-1234-4234-8234-{i:012d}" for i in range(1, 7)]
    board = (
        '(kicad_pcb (net 1 "N1") (net 2 "N2") '
        + " ".join(
            f'(footprint "A" (layer "F.Cu") (at {x} {y}) (property "Reference" "R{i}") '
            f'(pad "1" smd rect (at 0 0) (size 0.9 1) (layers "F.Cu" "F.Mask") '
            f'(net {n} "N{n}") (uuid "{uids[i - 1]}")))'
            for i, (x, y, n) in enumerate(zip(xs, ys, nets), 1)
        )
        + ")"
    )
    ctx = C.build_report_context([("a.kicad_pcb", board)])

    def _rpt(pair_offset: int, as_json: bool, actual: float, uid_override=None) -> str:
        desc = f"Creepage distance violation (rule min creepage 0.5000 mm; actual {actual} mm)"
        items = []
        for idx in (1, 2):
            k = idx + pair_offset
            uid = uid_override[idx - 1] if uid_override is not None else uids[k - 1]
            items.append(
                {
                    "description": f"Pad 1 [N{idx}] of R{k} on F.Cu",
                    "uuid": uid,
                    "pos": {"x": xs[k - 1], "y": ys[k - 1]},
                }
            )
        if as_json:
            return json.dumps(
                {
                    "source": "a.kicad_pcb",
                    "coordinate_units": "mm",
                    "violations": [
                        {
                            "type": "creepage",
                            "description": desc,
                            "severity": "error",
                            "items": items,
                        }
                    ],
                    "unconnected_items": [],
                }
            )
        return (
            f"** Drc report for a.kicad_pcb **\n[creepage]: {desc}\n    ; error\n"
            + "".join(
                f"    @({it['pos']['x']} mm, {it['pos']['y']} mm): {it['description']}\n"
                for it in items
            )
        )

    for as_json in (False, True):
        ext = "a.json" if as_json else "a.rpt"
        exp = _rpt(0, as_json, 0.1).encode()
        gp = tmp_path / f"creep_{int(as_json)}.{'json' if as_json else 'rpt'}"

        # 1. Impossible actual on unchanged pads (0.1 -> 69.1 or 0.6 > min 0.5) MUST fail.
        for bad_actual in (69.1, 0.6):
            gp.write_text(_rpt(0, as_json, bad_actual), encoding="utf-8")
            assert (
                C.compare_file(
                    exp, str(gp), ext, "/ref", "/got", report_context_loader=lambda: ctx
                )
                is not None
            )

        # 2. Distant pair R3-R4 (69.1 mm gap) MUST fail regardless of reported actual.
        for cand_actual in (0.1, 69.1):
            gp.write_text(_rpt(2, as_json, cand_actual), encoding="utf-8")
            assert (
                C.compare_file(
                    exp, str(gp), ext, "/ref", "/got", report_context_loader=lambda: ctx
                )
                is not None
            )

        # 3. Bounded jitter on unchanged pads (0.1 -> 0.11 mm) MUST pass.
        gp.write_text(_rpt(0, as_json, 0.11), encoding="utf-8")
        assert (
            C.compare_file(
                exp, str(gp), ext, "/ref", "/got", report_context_loader=lambda: ctx
            )
            is None
        )

        # 4. Genuinely close alternative pair R5-R6 (0.1 mm gap, same nets) MUST pass.
        gp.write_text(_rpt(4, as_json, 0.1), encoding="utf-8")
        assert (
            C.compare_file(
                exp, str(gp), ext, "/ref", "/got", report_context_loader=lambda: ctx
            )
            is None
        )

    # 5. AUD-10: Unchanged JSON item stealing another known board item's UUID (R3's UUID)
    # MUST fail, while a fresh non-board generated UUID still passes.
    exp_json = _rpt(0, True, 0.1).encode()
    gp_uid = tmp_path / "creep_uid.json"
    gp_uid.write_text(
        _rpt(0, True, 0.1, uid_override=(uids[2], uids[1])), encoding="utf-8"
    )
    assert (
        C.compare_file(
            exp_json,
            str(gp_uid),
            "a.json",
            "/ref",
            "/got",
            report_context_loader=lambda: ctx,
        )
        is not None
    )
    fresh_uid = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
    gp_uid.write_text(
        _rpt(0, True, 0.1, uid_override=(fresh_uid, uids[1])), encoding="utf-8"
    )
    assert (
        C.compare_file(
            exp_json,
            str(gp_uid),
            "a.json",
            "/ref",
            "/got",
            report_context_loader=lambda: ctx,
        )
        is None
    )


def test_date_normalisation_preserves_hyphenated_and_underscored_part_numbers(
    tmp_path: Path,
):
    """QA-04: Hyphen- and underscore-attached date-shaped part numbers like
    MOD-2024-01-01-A vs MOD-2025-02-02-A must NOT be masked as <DAY>, while generated
    header timestamps still normalize cleanly."""
    bom_1 = "# Date: 2024-01-01T10:00:00Z\nRef,Value,MPN\nU1,MOD,MOD-2024-01-01-A\n"
    bom_2 = "# Date: 2024-01-01T10:00:00Z\nRef,Value,MPN\nU1,MOD,MOD-2025-02-02-A\n"
    bom_1_ts = (
        "# Date: 2026-05-06T12:34:56+00:00\nRef,Value,MPN\nU1,MOD,MOD-2024-01-01-A\n"
    )

    p2 = tmp_path / "bom_mod2.csv"
    p2.write_text(bom_2, encoding="utf-8")
    assert C.compare_file(bom_1.encode(), str(p2), "bom.csv", "/r", "/g") is not None

    p_ts = tmp_path / "bom_mod1_ts.pos"
    p_ts.write_text(bom_1_ts, encoding="utf-8")
    assert C.compare_file(bom_1.encode(), str(p_ts), "bom.pos", "/r", "/g") is None

    assert N.normalise("MOD-2024-01-01-A", "/r") == "MOD-2024-01-01-A"
    assert N.normalise("PART_2024-01-01", "/r") == "PART_2024-01-01"
    assert N.normalise("2024-01-01-REV2", "/r") == "2024-01-01-REV2"
    assert N.normalise("MAC=01:23:45:67:89", "/r") == "MAC=01:23:45:67:89"
    assert N.normalise('"2024-01-01"', "/r") == '"<DAY>"'
    assert N.normalise("2024-01-01 12:34:56", "/r") == "<DATE>"


def _build_schematic_semantics_pdf(
    *,
    include_popups: bool = True,
    include_sub_popup: bool = True,
    include_links: bool = True,
    include_metadata: bool = True,
    author: str | None = None,
    subject: str | None = None,
    popup_style: str = "js",
    use_utf16_info: bool = False,
    nm_only_popup: bool = False,
    zero_area_link: bool = False,
    bare_dest_link: bool = False,
    margin_placed: bool = False,
    extra_unrelated_annot: bool = False,
    vector_only_streams: bool = False,
) -> bytes:
    """Construct a valid 2-page A4-landscape PDF exercising combinations of schematic PDF
    popups (root R1 + subsheet R2), bidirectional hierarchical links anchored to fixture
    element regions, and Author/Subject metadata."""
    from verifier.checks import test_pdf_semantics as PS

    author_val = PS.AUTHOR_VALUE if author is None else author
    subject_val = PS.SUBJECT_VALUE if subject is None else subject

    objs: dict[int, bytes] = {}
    objs[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objs[2] = b"<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>"

    p1_annots: list[str] = []
    p2_annots: list[str] = []
    next_id = 8

    # Element rects in A4 landscape PDF points (842 x 595 pt, Y-up) matching KiCad 10.0.8:
    subsheet_rect = (
        "[288 394 288 451]"
        if zero_area_link
        else ("[10 10 30 30]" if margin_placed else "[288 387 375 458]")
    )
    siga_rect = "[10 10 30 30]" if margin_placed else "[125 434 145 440]"
    sym_rect = "[10 10 30 30]" if margin_placed else "[170 414 191 438]"

    if include_links:
        p1_dest = "[4 0 R]" if bare_dest_link else "[4 0 R /Fit]"
        objs[next_id] = (
            f"<< /Type /Annot /Subtype /Link /Rect {subsheet_rect} "
            f"/Border [0 0 0] /Dest {p1_dest} >>"
        ).encode("ascii")
        p1_annots.append(f"{next_id} 0 R")
        next_id += 1
        objs[next_id] = (
            f"<< /Type /Annot /Subtype /Link /Rect {siga_rect} "
            f"/Border [0 0 0] /A << /S /GoTo /D [3 0 R /Fit] >> >>"
        ).encode("ascii")
        p2_annots.append(f"{next_id} 0 R")
        next_id += 1

    if include_popups:
        targets: list[tuple[list[str], str, str, str]] = [
            (p1_annots, "R1", "10k", PS.ROOT_MPN_VALUE)
        ]
        if include_sub_popup:
            targets.append((p2_annots, "R2", "4.7k", PS.SUB_MPN_VALUE))
        for annot_list, ref, val, mpn in targets:
            if nm_only_popup:
                objs[next_id] = (
                    f"<< /Type /Annot /Subtype /Text /Rect {sym_rect} "
                    f"/NM (MPN: {mpn}) >>"
                ).encode("latin-1")
            elif popup_style == "freetext":
                objs[next_id] = (
                    f"<< /Type /Annot /Subtype /FreeText /Rect {sym_rect} "
                    f"/Contents (Reference: {ref}\\nValue: {val}\\nFootprint: {PS.FOOTPRINT_VALUE}\\nMPN: {mpn}) >>"
                ).encode("latin-1")
            elif popup_style == "inert_js":
                objs[next_id] = (
                    f"<< /Type /Annot /Subtype /Link /Rect {sym_rect} "
                    f"/A << /S /JavaScript /JS (// MPN: {mpn}) >> >>"
                ).encode("latin-1")
            elif popup_style == "commented_alert":
                js_code = (
                    f'// app.alert("MPN: {mpn}");\n/* popUpMenu("{mpn}"); */'
                ).encode("latin-1")
                objs[next_id] = (
                    f"<< /Type /Annot /Subtype /Link /Rect {sym_rect} ".encode("ascii")
                    + b"/A << /S /JavaScript /JS ("
                    + js_code
                    + b") >> >>"
                )
            elif popup_style == "unrelated_alert":
                js_code = f'// MPN: {mpn}\napp.alert("unrelated message");'.encode(
                    "latin-1"
                )
                objs[next_id] = (
                    f"<< /Type /Annot /Subtype /Link /Rect {sym_rect} ".encode("ascii")
                    + b"/A << /S /JavaScript /JS ("
                    + js_code
                    + b") >> >>"
                )
            elif popup_style == "aa_mouseup":
                js_code = (
                    f'app.alert("Reference: {ref}\\nValue: {val}\\n'
                    f'Footprint: {PS.FOOTPRINT_VALUE}\\nMPN: {mpn}");'
                ).encode("latin-1")
                objs[next_id] = (
                    f"<< /Type /Annot /Subtype /Widget /Rect {sym_rect} ".encode(
                        "ascii"
                    )
                    + b"/AA << /U << /S /JavaScript /JS ("
                    + js_code
                    + b") >> >> >>"
                )
            elif popup_style == "js":
                js_code = (
                    f'app.popUpMenu("Reference = {ref}", "Value = {val}", '
                    f'"Footprint = {PS.FOOTPRINT_VALUE}", "MPN = {mpn}");'
                ).encode("latin-1")
                objs[next_id] = (
                    f"<< /Type /Annot /Subtype /Link /Rect {sym_rect} ".encode("ascii")
                    + b"/A << /S /JavaScript /JS ("
                    + js_code
                    + b") >> >>"
                )
            else:
                objs[next_id] = (
                    f"<< /Type /Annot /Subtype /Text /Rect {sym_rect} "
                    f"/T ({ref}) /Contents (Reference: {ref}\\nValue: {val}\\n"
                    f"Footprint: {PS.FOOTPRINT_VALUE}\\nMPN: {mpn}) >>"
                ).encode("latin-1")
            annot_list.append(f"{next_id} 0 R")
            next_id += 1

    if extra_unrelated_annot:
        objs[next_id] = (
            b"<< /Type /Annot /Subtype /Text /Rect [300 300 320 320] "
            b"/Contents (Review note: checked) >>"
        )
        p1_annots.append(f"{next_id} 0 R")
        next_id += 1

    if vector_only_streams:
        stream1 = b"0 0 0 RG 10 10 822 575 re S 164 411 29 28 re S 288 394 86 57 re S\n"
        stream2 = b"0 0 0 RG 10 10 822 575 re S 102 425 46 23 re S 164 411 29 28 re S\n"
    else:
        stream1 = (
            b"0 0 0 rg 10 10 822 575 re S\n"
            b"BT /F1 12 Tf 72 500 Td (R1 10k SubSheet SIG_A) Tj ET\n"
        )
        stream2 = (
            b"0 0 0 rg 10 10 822 575 re S\n"
            b"BT /F1 12 Tf 72 500 Td (R2 4.7k SIG_A) Tj ET\n"
        )
    objs[5] = (
        f"<< /Length {len(stream1)} >>\nstream\n".encode("ascii")
        + stream1
        + b"endstream"
    )
    objs[6] = (
        f"<< /Length {len(stream2)} >>\nstream\n".encode("ascii")
        + stream2
        + b"endstream"
    )
    objs[7] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    p1_a = f" /Annots [{' '.join(p1_annots)}]" if p1_annots else ""
    p2_a = f" /Annots [{' '.join(p2_annots)}]" if p2_annots else ""
    objs[3] = (
        f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 842 595] "
        f"/Resources << /Font << /F1 7 0 R >> >> /Contents 5 0 R{p1_a} >>"
    ).encode("ascii")
    objs[4] = (
        f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 842 595] "
        f"/Resources << /Font << /F1 7 0 R >> >> /Contents 6 0 R{p2_a} >>"
    ).encode("ascii")

    info_id = next_id
    if include_metadata:
        if use_utf16_info:
            a_hex = (b"\xfe\xff" + author_val.encode("utf-16-be")).hex().upper()
            s_hex = (b"\xfe\xff" + subject_val.encode("utf-16-be")).hex().upper()
            objs[info_id] = (
                f"<< /Creator (KiCad) /Author <{a_hex}> /Subject <{s_hex}> >>"
            ).encode("ascii")
        else:
            objs[info_id] = (
                f"<< /Creator (KiCad) /Author ({author_val}) "
                f"/Subject ({subject_val}) >>"
            ).encode("ascii")
    else:
        objs[info_id] = b"<< /Creator (KiCad) >>"

    out = bytearray(b"%PDF-1.4\n")
    offs: dict[int, int] = {}
    for oid in range(1, info_id + 1):
        offs[oid] = len(out)
        out += f"{oid} 0 obj\n".encode("ascii") + objs[oid] + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {info_id + 1}\n0000000000 65535 f \n".encode("ascii")
    for oid in range(1, info_id + 1):
        out += f"{offs[oid]:010d} 00000 n \n".encode("ascii")
    out += (
        f"trailer\n<< /Size {info_id + 1} /Root 1 0 R /Info {info_id} 0 R >>\n"
        f"startxref\n{xref}\n%%EOF\n"
    ).encode("ascii")
    return bytes(out)


def _mock_schematic_pages(
    *, border_only: bool = False, omit_p1_wire: bool = False
) -> tuple[np.ndarray, np.ndarray]:
    """Build two distinct A4-landscape (420x595, 2 px/mm) schematic-like RGB pages with
    border frame and localized fixture elements at exact schematic mm positions."""
    p1 = np.full((420, 595, 3), 255, dtype=np.int16)
    p2 = np.full((420, 595, 3), 255, dtype=np.int16)
    for p in (p1, p2):
        p[10:14, 10:585] = 0
        p[406:410, 10:585] = 0
        p[10:410, 10:14] = 0
        p[10:410, 581:585] = 0
    if not border_only:
        # Page 1: R1 (60.96, 59.69 mm -> x~122, y~119), wire (y~112, x=122..203), SubSheet (x=203..264, y=102..142)
        p1[110:128, 118:126] = 0
        if not omit_p1_wire:
            p1[111:113, 122:203] = 0
        p1[102:142, 203:264] = 0
        # Page 2: SIG_A (x=76..102, y=108..116), wire (x=102..122, y=111..113), R2 (x=118..126, y=110..128)
        p2[108:116, 76:102] = 0
        p2[111:113, 102:122] = 0
        p2[110:128, 118:126] = 0
    return p1, p2


def test_schematic_pdf_semantics_check_and_runner_scoring(tmp_path: Path, monkeypatch):
    """QA-03 / QA-09 / QA-10 / QA-11 / QA-12: Verify schematic PDF property popups on both
    root and subsheet, element-anchored clickable rects, strict popup mechanisms (rejecting
    /FreeText, /NM-only, inert JS, margin-moved annotations), localized drawn fixture
    elements without pdftotext (accepting pure vector stroke fonts), and runner scoring."""
    from verifier import runner as RUNNER
    from verifier.checks import test_pdf_semantics as PS
    from verifier.contracts import CheckResult

    # 0. QA-13: All cases use the exact same neutral output basename.
    assert {c.out_rel for c in PS.PDF_SEMANTICS_CASES} == {PS.NEUTRAL_OUTPUT_NAME}

    # 1. Pure PDF semantic parser accepts direct JS, /AA /U mouse-up JS, and /Text popups
    # (with both R1 & R2) + UTF-16BE + pure vector-only stroke-font streams.
    for style, utf16, vec_only in (
        ("js", False, False),
        ("aa_mouseup", False, False),
        ("text", True, True),
    ):
        pdf_def = _build_schematic_semantics_pdf(
            include_popups=True,
            include_links=True,
            include_metadata=True,
            popup_style=style,
            use_utf16_info=utf16,
            vector_only_streams=vec_only,
        )
        info = PS.inspect_schematic_pdf(pdf_def)
        assert PS.verify_pdf_semantics_info(info, PS.PDF_SEMANTICS_CASES[0]) is None
        for excl_case in PS.PDF_SEMANTICS_CASES[1:4]:
            assert PS.verify_pdf_semantics_info(info, excl_case) is not None

    # 2. QA-09 & AUD-20 negative checks: missing subsheet popup, /NM-only, zero-area link,
    # bare 1-element [page_ref] destination, margin-moved annotations, /FreeText, inert JS,
    # commented-out alert, and unrelated alert with MPN only in comment.
    for bad_kwargs in (
        {"include_sub_popup": False},
        {"nm_only_popup": True},
        {"zero_area_link": True},
        {"bare_dest_link": True},
        {"margin_placed": True},
        {"popup_style": "freetext"},
        {"popup_style": "inert_js"},
        {"popup_style": "commented_alert"},
        {"popup_style": "unrelated_alert"},
    ):
        bad_pdf = _build_schematic_semantics_pdf(**bad_kwargs)
        assert (
            PS.verify_pdf_semantics_info(
                PS.inspect_schematic_pdf(bad_pdf), PS.PDF_SEMANTICS_CASES[0]
            )
            is not None
        ), f"should reject {bad_kwargs}"

    # QA-15: Exact decoded Author/Subject equality rejects concatenated/extra metadata strings.
    pdf_concat_meta = _build_schematic_semantics_pdf(
        author=f"{PS.AUTHOR_VALUE} {PS.OVERRIDE_AUTHOR_VALUE}",
        subject=f"{PS.SUBJECT_VALUE} {PS.OVERRIDE_SUBJECT_VALUE}",
    )
    info_concat = PS.inspect_schematic_pdf(pdf_concat_meta)
    assert (
        PS.verify_pdf_semantics_info(info_concat, PS.PDF_SEMANTICS_CASES[0]) is not None
    )
    assert (
        PS.verify_pdf_semantics_info(info_concat, PS.PDF_SEMANTICS_CASES[4]) is not None
    )

    # Unrelated non-property annotation must NOT falsely fail --exclude-pdf-property-popups.
    pdf_unrelated_annot = _build_schematic_semantics_pdf(
        include_popups=False, extra_unrelated_annot=True
    )
    assert (
        PS.verify_pdf_semantics_info(
            PS.inspect_schematic_pdf(pdf_unrelated_annot), PS.PDF_SEMANTICS_CASES[1]
        )
        is None
    )

    # Mock renderer using the authentic KiCad-rendered reference pages for this fixture.
    ref1, ref2 = PS._load_pdf_reference_pages()
    p1_good, p2_good = ref1.copy(), ref2.copy()
    p1_wrong_val = ref1.copy()
    # Corrupt visible R1 value region ("10k" -> black block / wrong text) while keeping annotations intact.
    p1_wrong_val[220:260, 240:300] = 0
    p1_disconnected = ref1.copy()
    # Erase the wire between R1 and SubSheet (x=61..101 mm, y=55.88 mm -> ~240..400 px, y~215..225 px).
    bg_color = ref1[10, 10]
    p1_disconnected[205:235, 250:390] = bg_color
    blank_page = np.full(ref1.shape, 255, dtype=np.int16)
    monkeypatch.setattr(
        REN, "pages", lambda p, k, **kw: [p1_good.copy(), p2_good.copy()]
    )

    pdf_pool = tmp_path / "_pdf_pool"
    pdf_pool.mkdir()
    pdf_manifest: dict[str, str] = {}
    for vector_only in (False, True):
        for popups, links, meta in (
            (True, True, True),
            (False, True, True),
            (True, False, True),
            (True, True, False),
        ):
            for author, subject in (
                (PS.AUTHOR_VALUE, PS.SUBJECT_VALUE),
                (PS.OVERRIDE_AUTHOR_VALUE, PS.OVERRIDE_SUBJECT_VALUE),
            ):
                key = f"{int(popups)}{int(links)}{int(meta)}|{author}|{subject}|{int(vector_only)}"
                fpath = pdf_pool / f"p_{len(pdf_manifest)}.pdf"
                fpath.write_bytes(
                    _build_schematic_semantics_pdf(
                        include_popups=popups,
                        include_links=links,
                        include_metadata=meta,
                        author=author,
                        subject=subject,
                        vector_only_streams=vector_only,
                    )
                )
                pdf_manifest[key] = str(fpath)
    manifest_path = pdf_pool / "manifest.json"
    manifest_path.write_text(json.dumps(pdf_manifest), encoding="utf-8")

    def _make_stub_cli(mode: str) -> Path:
        app = tmp_path / f"app_{mode}"
        bin_dir = app / "bin"
        bin_dir.mkdir(parents=True, exist_ok=True)
        cli = bin_dir / "kicad-cli"
        cli.write_text(
            f"#!{sys.executable}\n"
            "import json, shutil, sys\n"
            "from pathlib import Path\n"
            f"MANIFEST = json.loads(Path({str(manifest_path)!r}).read_text(encoding='utf-8'))\n"
            f"MODE = {mode!r}\n"
            "args = sys.argv[1:]\n"
            "if MODE == 'nop':\n"
            "    sys.exit(1)\n"
            "out = args[args.index('-o') + 1]\n"
            "pro = json.loads(Path('pdf_sem.kicad_pro').read_text(encoding='utf-8'))\n"
            "tv = dict(pro.get('text_variables', {}))\n"
            "if MODE != 'ignore_override':\n"
            "    for i, a in enumerate(args):\n"
            "        if a == '-D' and i + 1 < len(args) and '=' in args[i + 1]:\n"
            "            k, v = args[i + 1].split('=', 1)\n"
            "            tv[k] = v\n"
            "popups = '--exclude-pdf-property-popups' not in args or MODE == 'ignore_popups'\n"
            "links = '--exclude-pdf-hierarchical-links' not in args or MODE == 'ignore_links'\n"
            "meta = '--exclude-pdf-metadata' not in args or MODE == 'ignore_meta'\n"
            "key = f\"{int(popups)}{int(links)}{int(meta)}|{tv.get('AUTHOR', '')}|{tv.get('SUBJECT', '')}|{int(MODE == 'vector')}\"\n"
            "shutil.copyfile(MANIFEST[key], out)\n"
            "print(f\"Plotted to '{out}'.\")\n"
            "print('Done.')\n",
            encoding="utf-8",
        )
        cli.chmod(0o755)
        return app

    work = tmp_path / "work"
    work.mkdir()

    def _ctx(app: Path) -> VerificationContext:
        return VerificationContext(
            app=app,
            dataset=tmp_path,
            tests=(),
            output=tmp_path,
            uid=0,
            gid=0,
            workers=1,
            build_timeout=60.0,
            work=work,
        )

    # 3. Compliant stub (and pure vector-font PDF with zero selectable text!) passes all 5 cases.
    for mode in ("ok", "vector"):
        ctx_ok = _ctx(_make_stub_cli(mode))
        res_ok = PS.test_pdf_semantics(ctx_ok)
        assert res_ok.status == "passed"
        assert res_ok.metrics["tests_passed"] == 5.0
        assert all(
            all(ok for ok, _ in out.values()) for out in ctx_ok.outcomes.values()
        )

    # 4. Ignoring each flag (or -D override) individually fails the corresponding case.
    for mode, failed_rec in (
        ("ignore_popups", "pdf_semantics/exclude_property_popups"),
        ("ignore_links", "pdf_semantics/exclude_hierarchical_links"),
        ("ignore_meta", "pdf_semantics/exclude_metadata"),
        ("ignore_override", "pdf_semantics/define_var_override"),
    ):
        ctx_bad = _ctx(_make_stub_cli(mode))
        res_bad = PS.test_pdf_semantics(ctx_bad)
        assert res_bad.status == "failed"
        assert res_bad.metrics["tests_passed"] == 4.0
        assert ctx_bad.outcomes[failed_rec]["pdf_semantics"][0] is False

    # 5. Independent KiCad reference appearance check rejects wrong visible values,
    #    disconnected wires, blank pages, and duplicated pages even when annotations match.
    for bad_imgs in (
        (p1_wrong_val, p2_good),
        (p1_disconnected, p2_good),
        (blank_page, blank_page),
        (p1_good, p1_good),
    ):
        monkeypatch.setattr(
            REN,
            "pages",
            lambda p, k, imgs=bad_imgs, **kw: [imgs[0].copy(), imgs[1].copy()],
        )
        ctx_bad_img = _ctx(_make_stub_cli("ok"))
        res_bad_img = PS.test_pdf_semantics(ctx_bad_img)
        assert res_bad_img.status == "failed"
        assert ctx_bad_img.outcomes["pdf_semantics/default"]["render"][0] is False

    # 6. Decoupled variants: render timeout/failure ONLY on default fails ONLY default
    #    while the 4 working non-default variants still pass independently!
    render_calls = {"n": 0}

    def _timeout_first_render(p, k, **kw):
        render_calls["n"] += 1
        if render_calls["n"] == 1:
            raise subprocess.TimeoutExpired(["pdftoppm"], 60)
        return [p1_good.copy(), p2_good.copy()]

    monkeypatch.setattr(REN, "pages", _timeout_first_render)
    ctx_def_fail = _ctx(_make_stub_cli("ok"))
    res_def_fail = PS.test_pdf_semantics(ctx_def_fail)
    assert res_def_fail.status == "failed"
    assert res_def_fail.metrics["tests_passed"] == 4.0
    assert ctx_def_fail.outcomes["pdf_semantics/default"]["render"][0] is False
    for non_def in PS.PDF_SEMANTICS_CASES[1:]:
        assert all(ok for ok, _ in ctx_def_fail.outcomes[non_def.record].values())

    # 7. Nop stub fails all 4 cases (0/4).
    monkeypatch.setattr(
        REN, "pages", lambda p, k, **kw: [p1_good.copy(), p2_good.copy()]
    )
    ctx_nop = _ctx(_make_stub_cli("nop"))
    res_nop = PS.test_pdf_semantics(ctx_nop)
    assert res_nop.status == "failed"
    assert res_nop.metrics["tests_passed"] == 0.0

    # 8. Runner integrates pdf_semantics into family_scores and final reward.
    monkeypatch.setattr(
        RUNNER,
        "CHECKS",
        (
            ("build", lambda c: CheckResult("build", "passed", "ok"), ()),
            ("pdf_semantics", PS.test_pdf_semantics, ("build",)),
        ),
    )
    vr_ok = RUNNER.verify(_ctx(_make_stub_cli("ok")))
    assert vr_ok.passed is True
    assert vr_ok.metrics["family/sch-pdf-semantics"] == 1.0
    assert vr_ok.metrics["reward"] == 1.0

    vr_bad = RUNNER.verify(_ctx(_make_stub_cli("ignore_popups")))
    assert vr_bad.passed is False
    assert vr_bad.metrics["family/sch-pdf-semantics"] == 0.8
    assert vr_bad.metrics["reward"] == 0.0


def test_creepage_rejects_swapped_measurements_across_grouped_pairs(tmp_path: Path):
    """AUD-14: Grouped creepage fast paths must bind each endpoint pair to its own
    measurement so swapping `(0.1, 0.4)` -> `(0.4, 0.1)` is rejected in both text and JSON,
    while whole-block reordering and legitimate jitter still pass."""
    xs = (10, 11, 150, 151.3)
    uids = [f"12345678-1234-4234-8234-{i:012d}" for i in range(1, 5)]
    board = (
        '(kicad_pcb (net 1 "A") (net 2 "B") '
        + " ".join(
            f'(footprint "P" (layer "F.Cu") (at {x} 10) (property "Reference" "R{i}") '
            f'(pad "1" smd rect (at 0 0) (size 0.9 1) (layers "F.Cu" "F.Mask") '
            f'(net {1 + i % 2} "{"AB"[i % 2]}") (uuid "{uids[i]}")))'
            for i, x in enumerate(xs)
        )
        + ")"
    )
    ctx = C.build_report_context([("a.kicad_pcb", board)])

    def _report(
        ds: tuple[float, float], as_json: bool, *, reverse_blocks: bool = False
    ):
        pairs = [0, 1]
        if reverse_blocks:
            pairs = [1, 0]
        if as_json:
            viols = []
            for k in pairs:
                items = [
                    {
                        "description": f"Pad 1 [{'AB'[i % 2]}] of R{i} on F.Cu",
                        "uuid": uids[i],
                        "pos": {"x": xs[i], "y": 10},
                    }
                    for i in (2 * k, 2 * k + 1)
                ]
                viols.append(
                    {
                        "type": "creepage",
                        "description": f"Creepage violation (minimum 0.5 mm; actual {ds[k]} mm)",
                        "severity": "error",
                        "items": items,
                    }
                )
            return json.dumps(
                {
                    "source": "a.kicad_pcb",
                    "coordinate_units": "mm",
                    "violations": viols,
                    "unconnected_items": [],
                }
            )
        s = "** Drc report for a.kicad_pcb **\n"
        for k in pairs:
            s += f"[creepage]: Creepage violation (minimum 0.5 mm; actual {ds[k]} mm)\n    ; error\n"
            for i in (2 * k, 2 * k + 1):
                s += (
                    f"    @({xs[i]} mm, 10 mm): Pad 1 [{'AB'[i % 2]}] of R{i} on F.Cu\n"
                )
        return s

    for as_json in (False, True):
        ext = "a.json" if as_json else "a.rpt"
        exp = _report((0.1, 0.4), as_json).encode()
        gp = tmp_path / f"grp_creep_{int(as_json)}.{'json' if as_json else 'rpt'}"

        # Whole-block reordering passes.
        gp.write_text(
            _report((0.1, 0.4), as_json, reverse_blocks=True), encoding="utf-8"
        )
        assert (
            C.compare_file(
                exp, str(gp), ext, "/ref", "/got", report_context_loader=lambda: ctx
            )
            is None
        )

        # Legitimate jitter on unchanged pairs passes.
        gp.write_text(_report((0.1, 0.401), as_json), encoding="utf-8")
        assert (
            C.compare_file(
                exp, str(gp), ext, "/ref", "/got", report_context_loader=lambda: ctx
            )
            is None
        )

        # Exact swap (0.4, 0.1) and jittered swap (0.4, 0.101) MUST both fail.
        for bad_ds in ((0.4, 0.1), (0.4, 0.101)):
            gp.write_text(_report(bad_ds, as_json), encoding="utf-8")
            assert (
                C.compare_file(
                    exp, str(gp), ext, "/ref", "/got", report_context_loader=lambda: ctx
                )
                is not None
            )


def test_date_and_duration_normalisation_preserve_slash_ids_and_component_specs(
    tmp_path: Path,
):
    """QA-04: Exported files must NOT mask quoted BOM dates ("2024-01-01" vs "2025-02-02"),
    slash-delimited IDs (MOD/2024-01-01/A), or durations ("Load time: 2 ms" vs "9 ms"),
    while generated file metadata headers/fields and CLI stdout/stderr streams still normalize."""
    bom_a = (
        "# Date: 2024-01-01T10:00:00Z\n"
        "Ref,MPN,SpecDate,Desc\n"
        'U1,"MOD/2024-01-01/A","2024-01-01","Load time: 2 ms"\n'
    )
    bom_b = (
        "# Date: 2024-01-01T10:00:00Z\n"
        "Ref,MPN,SpecDate,Desc\n"
        'U1,"MOD/2025-02-02/A","2024-01-01","Load time: 2 ms"\n'
    )
    bom_c = (
        "# Date: 2024-01-01T10:00:00Z\n"
        "Ref,MPN,SpecDate,Desc\n"
        'U1,"MOD/2024-01-01/A","2025-02-02","Load time: 2 ms"\n'
    )
    bom_d = (
        "# Date: 2024-01-01T10:00:00Z\n"
        "Ref,MPN,SpecDate,Desc\n"
        'U1,"MOD/2024-01-01/A","2024-01-01","Load time: 9 ms"\n'
    )
    bom_ts = (
        "# Date: 2026-08-09T12:34:56Z\n"
        "Ref,MPN,SpecDate,Desc\n"
        'U1,"MOD/2024-01-01/A","2024-01-01","Load time: 2 ms"\n'
    )

    for bad_text in (bom_b, bom_c, bom_d):
        p = tmp_path / "bom_bad.csv"
        p.write_text(bad_text, encoding="utf-8")
        assert C.compare_file(bom_a.encode(), str(p), "bom.csv", "/r", "/g") is not None

    p_ok = tmp_path / "bom_ok.pos"
    p_ok.write_text(bom_ts, encoding="utf-8")
    assert C.compare_file(bom_a.encode(), str(p_ok), "bom.pos", "/r", "/g") is None

    # JSON generated "date" field normalizes while sibling component fields stay intact.
    j_a = '{"date":"2024-01-01T00:00:00Z","spec_date":"2024-01-01","note":"Load time: 2 ms"}'
    j_ok = '{"date":"2026-09-09T12:00:00Z","spec_date":"2024-01-01","note":"Load time: 2 ms"}'
    j_bad = '{"date":"2024-01-01T00:00:00Z","spec_date":"2025-02-02","note":"Load time: 2 ms"}'
    pj_ok = tmp_path / "meta_ok.json"
    pj_ok.write_text(j_ok, encoding="utf-8")
    assert C.compare_file(j_a.encode(), str(pj_ok), "stats.json", "/r", "/g") is None
    pj_bad = tmp_path / "meta_bad.json"
    pj_bad.write_text(j_bad, encoding="utf-8")
    assert (
        C.compare_file(j_a.encode(), str(pj_bad), "stats.json", "/r", "/g") is not None
    )

    # Exported files never mask durations; CLI streams still normalize KiCad step timings.
    assert N.normalise("Load time: 2 ms", "/r", is_stream=False) == "Load time: 2 ms"
    assert N.normalise('"2024-01-01"', "/r", is_stream=False) == '"2024-01-01"'
    assert N.normalise("MOD/2024-01-01/A", "/r") == "MOD/2024-01-01/A"
    assert N.normalise("Delay time: 2 ms", "/r") == "Delay time: 2 ms"
    assert N.normalise("Export time 0.929 s", "/r") == "Export time <DURATION> s"
    assert N.normalise("Rendering time 0.148 s", "/r") == "Rendering time <DURATION> s"
    assert N.normalise("Elapsed time: 42 ms", "/r") == "Elapsed time: <DURATION> ms"
    assert N.normalise("Total time 1.25 s", "/r") == "Total time <DURATION> s"
    assert (
        C.compare_stream("Export time 0.929 s\n", "Export time 1.412 s\n", "/r", "/g")
        is None
    )


def test_mask_bridge_arc_swept_trace_not_filled_triangle(tmp_path: Path):
    """AUD-15: Curved copper arcs on F.Cu must be assigned to mask regions using their
    swept trace segments, not a filled 3-point triangle spanning the arc interior."""
    board_base = (
        '(kicad_pcb (setup (pad_to_mask_clearance 0.1)) (net 1 "A") (net 2 "B") '
        '(footprint "P" (layer "F.Cu") (at 20 17) (property "Reference" "R0") '
        '(pad "1" smd rect (at 0 0) (size 0.9 1) (layers "F.Cu" "F.Mask") (net 1 "A"))) '
        '(footprint "P" (layer "F.Cu") (at 21 17) (property "Reference" "R1") '
        '(pad "1" smd rect (at 0 0) (size 0.9 1) (layers "F.Cu" "F.Mask") (net 2 "B"))) '
    )
    # Semicircle arching around (20, 10), several mm away from pads at (20, 17)/(21, 17).
    far_arc = '(arc (start 10 20) (mid 20 10) (end 30 20) (width 0.25) (layer "F.Cu") (net 2))'
    # Arc whose swept curve actually crosses through (21, 17).
    near_arc = '(arc (start 18 20) (mid 21 17) (end 24 20) (width 0.25) (layer "F.Cu") (net 2))'

    head = (
        "** Drc report for a.kicad_pcb **\n"
        "[solder_mask_bridge]: Front solder mask aperture bridges items with different nets\n"
        "    ; error\n"
    )
    exp_rpt = (
        head
        + "    @(20 mm, 17 mm): Pad 1 [A] of R0 on F.Cu\n"
        + "    @(21 mm, 17 mm): Pad 1 [B] of R1 on F.Cu\n"
    ).encode()

    got_far = tmp_path / "got_far_arc.rpt"
    got_far.write_text(
        head
        + "    @(20 mm, 17 mm): Pad 1 [A] of R0 on F.Cu\n"
        + "    @(10 mm, 20 mm): Arc [B] on F.Cu\n",
        encoding="utf-8",
    )
    ctx_far = C.build_report_context([("a.kicad_pcb", board_base + far_arc + ")")])
    assert (
        C.compare_file(
            exp_rpt,
            str(got_far),
            "a.rpt",
            "/ref",
            "/got",
            report_context_loader=lambda: ctx_far,
        )
        is not None
    )

    got_near = tmp_path / "got_near_arc.rpt"
    got_near.write_text(
        head
        + "    @(20 mm, 17 mm): Pad 1 [A] of R0 on F.Cu\n"
        + "    @(21 mm, 17 mm): Arc [B] on F.Cu\n",
        encoding="utf-8",
    )
    ctx_near = C.build_report_context([("a.kicad_pcb", board_base + near_arc + ")")])
    assert (
        C.compare_file(
            exp_rpt,
            str(got_near),
            "a.rpt",
            "/ref",
            "/got",
            report_context_loader=lambda: ctx_near,
        )
        is None
    )


def test_creepage_rejects_repeated_copies_wrong_layer_and_skew_actual(tmp_path: Path):
    """AUD-16, AUD-17, AUD-18:
    - Ten distinct physical creepage sites cannot be replaced by ten copies of `(R0, R1)`.
    - Changing `F.Cu` to `B.Cu` or `In5.Cu` on F.Cu-only SMD pads is rejected.
    - `skew_out_of_range` preserves its actual measurement instead of stripping it."""
    uids = [f"12345678-1234-4234-8234-{i:012d}" for i in range(20)]
    board = '(kicad_pcb (net 1 "A") (net 2 "B") '
    text_blocks: list[str] = []
    json_viols: list[dict] = []
    for i in range(20):
        x = 10 + 15 * (i // 2) + (i % 2)
        n = "AB"[i % 2]
        board += (
            f'(footprint "P" (layer "F.Cu") (at {x} 10) (property "Reference" "R{i}") '
            f'(pad "1" smd rect (at 0 0) (size 0.9 1) (layers "F.Cu" "F.Mask") '
            f'(net {1 + i % 2} "{n}") (uuid "{uids[i]}"))) '
        )
        if i % 2 == 0:
            text_blocks.append(
                "[creepage]: Creepage violation (minimum 0.5 mm; actual 0.1 mm)\n"
                "    ; error\n"
            )
            json_viols.append(
                {
                    "type": "creepage",
                    "description": "Creepage violation (minimum 0.5 mm; actual 0.1 mm)",
                    "severity": "error",
                    "items": [],
                }
            )
        text_blocks[-1] += f"    @({x} mm, 10 mm): Pad 1 [{n}] of R{i} on F.Cu\n"
        json_viols[-1]["items"].append(
            {
                "description": f"Pad 1 [{n}] of R{i} on F.Cu",
                "uuid": uids[i],
                "pos": {"x": x, "y": 10},
            }
        )
    board += ")"
    ctx = C.build_report_context([("a.kicad_pcb", board)])

    # 1. Text format (AUD-16 & AUD-17)
    def _tr(blocks: list[str]) -> str:
        return "** Drc report for a.kicad_pcb **\n" + "".join(blocks)

    exp_t = _tr(text_blocks).encode()
    gt = tmp_path / "ten.rpt"

    # Reversed order passes
    gt.write_text(_tr(list(reversed(text_blocks))), encoding="utf-8")
    assert (
        C.compare_file(
            exp_t, str(gt), "a.rpt", "/ref", "/got", report_context_loader=lambda: ctx
        )
        is None
    )

    # Ten copies of R0/R1 MUST fail (AUD-16)
    gt.write_text(_tr(text_blocks[:1] * 10), encoding="utf-8")
    assert (
        C.compare_file(
            exp_t, str(gt), "a.rpt", "/ref", "/got", report_context_loader=lambda: ctx
        )
        is not None
    )

    # Wrong copper layers B.Cu / In5.Cu MUST fail (AUD-17)
    for bad_layer in ("B.Cu", "In5.Cu"):
        gt.write_text(_tr(text_blocks).replace("F.Cu", bad_layer), encoding="utf-8")
        assert (
            C.compare_file(
                exp_t,
                str(gt),
                "a.rpt",
                "/ref",
                "/got",
                report_context_loader=lambda: ctx,
            )
            is not None
        )

    # 2. JSON format (AUD-16 & AUD-17)
    def _jr(viols: list[dict]) -> str:
        return json.dumps(
            {
                "source": "a.kicad_pcb",
                "coordinate_units": "mm",
                "violations": viols,
                "unconnected_items": [],
            }
        )

    exp_j = _jr(json_viols).encode()
    gj = tmp_path / "ten.json"

    gj.write_text(_jr(list(reversed(json_viols))), encoding="utf-8")
    assert (
        C.compare_file(
            exp_j, str(gj), "a.json", "/ref", "/got", report_context_loader=lambda: ctx
        )
        is None
    )

    gj.write_text(_jr(json_viols[:1] * 10), encoding="utf-8")
    assert (
        C.compare_file(
            exp_j, str(gj), "a.json", "/ref", "/got", report_context_loader=lambda: ctx
        )
        is not None
    )

    # 3. AUD-18: skew_out_of_range must NOT strip actual measurement in text or JSON.
    skew_board = (
        '(kicad_pcb (net 1 "D+") '
        '(segment (start 0 0) (end 10 0) (width 0.25) (layer "F.Cu") (net 1) '
        f'(uuid "{uids[0]}")))'
    )
    skew_ctx = C.build_report_context([("a.kicad_pcb", skew_board)])
    exp_skew_t = (
        b"** Drc report for a.kicad_pcb **\n"
        b"[skew_out_of_range]: Track skew out of range (maximum 0.5 mm; actual 3.0 mm)\n"
        b"    ; error\n"
        b"    @(5 mm, 0 mm): Track [D+] on F.Cu, length 10.0 mm\n"
    )
    for bad_val in ("0 mm", "unknown"):
        g_st = tmp_path / "skew.rpt"
        g_st.write_text(
            exp_skew_t.decode().replace("3.0 mm", bad_val), encoding="utf-8"
        )
        assert (
            C.compare_file(
                exp_skew_t,
                str(g_st),
                "a.rpt",
                "/ref",
                "/got",
                report_context_loader=lambda: skew_ctx,
            )
            is not None
        )

    exp_skew_j = json.dumps(
        {
            "source": "a.kicad_pcb",
            "coordinate_units": "mm",
            "violations": [
                {
                    "type": "skew_out_of_range",
                    "description": "Track skew out of range (maximum 0.5 mm; actual 3.0 mm)",
                    "severity": "error",
                    "items": [
                        {
                            "description": "Track [D+] on F.Cu, length 10.0 mm",
                            "uuid": uids[0],
                            "pos": {"x": 5, "y": 0},
                        }
                    ],
                }
            ],
            "unconnected_items": [],
        }
    ).encode()
    for bad_val in ("0 mm", "unknown"):
        g_sj = tmp_path / "skew.json"
        g_sj.write_text(
            exp_skew_j.decode().replace("3.0 mm", bad_val), encoding="utf-8"
        )
        assert (
            C.compare_file(
                exp_skew_j,
                str(g_sj),
                "a.json",
                "/ref",
                "/got",
                report_context_loader=lambda: skew_ctx,
            )
            is not None
        )


def test_modern_copper_layer_ids_preserve_through_via_inner_layers(tmp_path: Path):
    """AUD-19: Modern KiCad 9/10 copper layer numbering (`F.Cu=0, B.Cu=2, In1.Cu=4, In2.Cu=6`)
    must sort physically (`F.Cu, In1.Cu, In2.Cu, B.Cu`) so through-vias `(layers F.Cu B.Cu)`
    connect inner layers while blind/buried vias span only their physical layer slice."""
    u1 = "11111111-1111-4111-8111-111111111111"
    u2 = "22222222-2222-4222-8222-222222222222"
    u3 = "33333333-3333-4333-8333-333333333333"
    u4 = "44444444-4444-4444-8444-444444444444"
    board = (
        "(kicad_pcb\n"
        "  (layers\n"
        '    (0 "F.Cu" signal)\n'
        '    (2 "B.Cu" signal)\n'
        '    (4 "In1.Cu" signal)\n'
        '    (6 "In2.Cu" signal)\n'
        "  )\n"
        '  (net 1 "SIG")\n'
        f'  (via (at 10 10) (size 0.8) (drill 0.4) (layers "F.Cu" "B.Cu") (net 1) (uuid "{u1}"))\n'
        f'  (via (at 20 10) (size 0.8) (drill 0.4) (layers "F.Cu" "B.Cu") (net 1) (uuid "{u2}"))\n'
        f'  (via (at 50 10) (size 0.8) (drill 0.4) (layers "F.Cu" "B.Cu") (net 1) (uuid "{u3}"))\n'
        f'  (segment (start 10 10) (end 20 10) (width 0.25) (layer "In1.Cu") (net 1) (uuid "{u4}"))\n'
        ")\n"
    )
    ctx = C.build_report_context([("modern.kicad_pcb", board)])
    b = ctx.select_board("modern.kicad_pcb")
    assert b is not None
    assert b.copper_layers == ("F.Cu", "In1.Cu", "In2.Cu", "B.Cu")
    assert b.vias[0].layers == frozenset({"F.Cu", "In1.Cu", "In2.Cu", "B.Cu"})

    # Vias 1 and 2 are connected via In1.Cu track, via 3 is isolated:
    # exchanging (via2, via3) -> (via1, via3) passes; (via1, via2) fails in both text & JSON.
    exp_t = (
        b"** Drc report for modern.kicad_pcb **\n"
        b"[unconnected_items]: Missing connection between items\n"
        b"    ; error\n"
        b"    @(20 mm, 10 mm): Via [SIG] on F.Cu - B.Cu\n"
        b"    @(50 mm, 10 mm): Via [SIG] on F.Cu - B.Cu\n"
    )
    gt_ok = tmp_path / "mod_ok.rpt"
    gt_ok.write_text(
        "** Drc report for modern.kicad_pcb **\n"
        "[unconnected_items]: Missing connection between items\n"
        "    ; error\n"
        "    @(10 mm, 10 mm): Via [SIG] on F.Cu - B.Cu\n"
        "    @(50 mm, 10 mm): Via [SIG] on F.Cu - B.Cu\n",
        encoding="utf-8",
    )
    assert (
        C.compare_file(
            exp_t,
            str(gt_ok),
            "a.rpt",
            "/ref",
            "/got",
            report_context_loader=lambda: ctx,
        )
        is None
    )

    gt_bad = tmp_path / "mod_bad.rpt"
    gt_bad.write_text(
        "** Drc report for modern.kicad_pcb **\n"
        "[unconnected_items]: Missing connection between items\n"
        "    ; error\n"
        "    @(10 mm, 10 mm): Via [SIG] on F.Cu - B.Cu\n"
        "    @(20 mm, 10 mm): Via [SIG] on F.Cu - B.Cu\n",
        encoding="utf-8",
    )
    assert (
        C.compare_file(
            exp_t,
            str(gt_bad),
            "a.rpt",
            "/ref",
            "/got",
            report_context_loader=lambda: ctx,
        )
        is not None
    )

    def _j(pair):
        return json.dumps(
            {
                "source": "modern.kicad_pcb",
                "coordinate_units": "mm",
                "violations": [],
                "unconnected_items": [
                    {
                        "type": "unconnected_items",
                        "description": "Missing connection between items",
                        "severity": "error",
                        "items": [
                            {
                                "description": "Via [SIG] on F.Cu - B.Cu",
                                "uuid": uid,
                                "pos": {"x": x, "y": 10},
                            }
                            for x, uid in pair
                        ],
                    }
                ],
            }
        )

    exp_j = _j(((20, u2), (50, u3))).encode()
    gj_ok = tmp_path / "mod_ok.json"
    gj_ok.write_text(_j(((10, u1), (50, u3))), encoding="utf-8")
    assert (
        C.compare_file(
            exp_j,
            str(gj_ok),
            "a.json",
            "/ref",
            "/got",
            report_context_loader=lambda: ctx,
        )
        is None
    )
    gj_bad = tmp_path / "mod_bad.json"
    gj_bad.write_text(_j(((10, u1), (20, u2))), encoding="utf-8")
    assert (
        C.compare_file(
            exp_j,
            str(gj_bad),
            "a.json",
            "/ref",
            "/got",
            report_context_loader=lambda: ctx,
        )
        is not None
    )


def test_csv_data_rows_with_header_like_prefixes_are_preserved(tmp_path: Path):
    """QA-04: CSV/TSV BOM rows whose values begin with header-like words such as
    `Generated,2024-01-01` vs `Generated,2025-02-02` must NEVER be masked as timestamps,
    while genuine generated headers in Gerber/Drill/Pos/XML/JSON/Netlist still normalize."""
    csv_a = "Value,MPN\nGenerated,2024-01-01\nCreated,2024-01-01\n#Part,2024-01-01\n"
    csv_b = "Value,MPN\nGenerated,2025-02-02\nCreated,2024-01-01\n#Part,2024-01-01\n"
    csv_c = "Value,MPN\nGenerated,2024-01-01\nCreated,2025-02-02\n#Part,2024-01-01\n"
    csv_d = "Value,MPN\nGenerated,2024-01-01\nCreated,2024-01-01\n#Part,2025-02-02\n"
    for bad in (csv_b, csv_c, csv_d):
        p = tmp_path / "bom_pref.csv"
        p.write_text(bad, encoding="utf-8")
        assert C.compare_file(csv_a.encode(), str(p), "bom.csv", "/r", "/g") is not None

    # QA-16: compare_report_invariants enforces exact integer counts and restricts string
    # decimal jitter to coordinate pairs (not standalone strings like 'rev 1.0000').
    imp_exp = json.dumps(
        {"count": 2, "note": "rev 1.0000", "w": ["at 10.000001, 20.000002"]}
    )
    imp_ok = json.dumps(
        {"count": 2, "note": "rev 1.0000", "w": ["at 10.000005, 20.000001"]}
    )
    assert C.compare_report_invariants(imp_exp, imp_ok) is None
    assert (
        C.compare_report_invariants(
            imp_exp,
            json.dumps(
                {
                    "count": 2.00005,
                    "note": "rev 1.0000",
                    "w": ["at 10.000001, 20.000002"],
                }
            ),
        )
        is not None
    )
    assert (
        C.compare_report_invariants(
            imp_exp,
            json.dumps(
                {"count": 2, "note": "rev 1.0001", "w": ["at 10.000001, 20.000002"]}
            ),
        )
        is not None
    )

    tsv_a = "Value\tMPN\nGenerated\t2024-01-01\n"
    tsv_b = "Value\tMPN\nGenerated\t2025-02-02\n"
    pt = tmp_path / "bom_pref.tsv"
    pt.write_text(tsv_b, encoding="utf-8")
    assert C.compare_file(tsv_a.encode(), str(pt), "bom.tsv", "/r", "/g") is not None

    # Genuine generated timestamps across KiCad formats still normalize cleanly.
    gbr_a = b"%TF.CreationDate,2024-01-01T10:00:00+00:00*%\nG04 Created 2024-01-01*\n"
    gbr_b = b"%TF.CreationDate,2026-09-09T12:34:56+00:00*%\nG04 Created 2026-09-09*\n"
    pg = tmp_path / "a.gbr"
    pg.write_bytes(gbr_b)
    assert C.compare_file(gbr_a, str(pg), "a.gbr", "/r", "/g") is None

    xml_a = b"<export><design><date>2024-01-01T10:00:00Z</date></design></export>\n"
    xml_b = b"<export><design><date>2026-09-09T12:00:00Z</date></design></export>\n"
    px = tmp_path / "bom.xml"
    px.write_bytes(xml_b)
    assert C.compare_file(xml_a, str(px), "bom.xml", "/r", "/g") is None


# ---------- v5 QA Regression Tests (AUD-01..06 & coverage findings) ----------


def test_aud01_3d_pdf_requires_valid_xref_startxref_and_eof():
    """AUD-01: 3D PDF comparison must reject documents missing xref/startxref/%%EOF or
    carrying trailing garbage, while preserving support for valid incremental updates."""
    base = _build_3d_pdf()
    assert M.is_3d_pdf(base)

    # Probe #7 reproduction: strip xref, startxref, and %%EOF (body + bare trailer only).
    xref_idx = base.find(b"\nxref\n")
    trailer_idx = base.find(b"\ntrailer\n")
    startxref_idx = base.find(b"\nstartxref\n")
    assert xref_idx > 0 and trailer_idx > xref_idx and startxref_idx > trailer_idx
    body_plus_trailer = base[:xref_idx] + base[trailer_idx:startxref_idx] + b"\n"
    assert M.compare_3d_pdf(base, body_plus_trailer) is not None
    assert not M.is_3d_pdf(body_plus_trailer)

    # Missing %%EOF after valid startxref -> must fail.
    no_eof = base[: base.rfind(b"%%EOF")]
    assert M.compare_3d_pdf(base, no_eof) is not None

    # Trailing non-whitespace garbage after %%EOF -> must fail.
    trailing_junk = base + b"JUNK\n"
    assert M.compare_3d_pdf(base, trailing_junk) is not None

    # Broken startxref offset pointing to non-xref offset -> must fail.
    bad_startxref = base[:startxref_idx] + b"\nstartxref\n12\n%%EOF\n"
    assert M.compare_3d_pdf(base, bad_startxref) is not None

    # Malformed classic xref missing trailer dictionary -> must fail.
    no_trailer = base[:trailer_idx] + f"\nstartxref\n{xref_idx + 1}\n%%EOF\n".encode()
    assert M.compare_3d_pdf(base, no_trailer) is not None

    # Valid incremental update with /Prev chain + renumbering still passes.
    upd_off = len(base)
    upd_obj7 = (
        b"7 0 obj\n<< /Creator (KiCad) /CreationDate (D:20261205101010Z) >>\nendobj\n"
    )
    upd_xref_off = upd_off + len(upd_obj7)
    inc_valid = (
        base
        + upd_obj7
        + f"xref\n7 1\n{upd_off:010d} 00000 n \n"
        f"trailer\n<< /Size 8 /Root 1 0 R /Info 7 0 R /Prev {xref_idx + 1} >>\n"
        f"startxref\n{upd_xref_off}\n%%EOF\n".encode()
    )
    assert M.compare_3d_pdf(base, inc_valid) is None


def test_aud02_ascii_stl_and_ply_reject_python_underscore_floats(tmp_path: Path):
    """AUD-02: ASCII STL and PLY must full-match strict ASCII decimal/scientific float
    grammar (rejecting `1_0_0` in normals, vertices, scalar floats, and list floats)
    while accepting valid scientific notation and finite rounding."""
    stl_ref = (
        "solid board\n"
        "facet normal 0 0 1\n"
        "outer loop\n"
        "vertex 0 0 0\n"
        "vertex 100 0 0\n"
        "vertex 0 100 0\n"
        "endloop\n"
        "endfacet\n"
        "endsolid board\n"
    )
    p_stl = tmp_path / "board.stl"
    # Probe #10: underscore vertex literal must fail.
    p_stl.write_text(stl_ref.replace("100", "1_0_0"), encoding="utf-8")
    assert (
        C.compare_file(stl_ref.encode(), str(p_stl), "board.stl", "/r", "/g")
        is not None
    )
    # Underscore normal literal must fail.
    p_stl.write_text(
        stl_ref.replace("normal 0 0 1", "normal 0 0 1_0e-1"), encoding="utf-8"
    )
    assert (
        C.compare_file(stl_ref.encode(), str(p_stl), "board.stl", "/r", "/g")
        is not None
    )
    # Valid scientific notation + rounding within tolerance must pass.
    p_stl.write_text(
        stl_ref.replace("100", "1.0000001e+02").replace(
            "normal 0 0 1", "normal 0.0 0.0 1.0e0"
        ),
        encoding="utf-8",
    )
    assert C.compare_file(stl_ref.encode(), str(p_stl), "board.stl", "/r", "/g") is None

    ply_ref = (
        "ply\n"
        "format ascii 1.0\n"
        "element vertex 3\n"
        "property float x\n"
        "property float y\n"
        "property float z\n"
        "element face 1\n"
        "property list uchar int vertex_indices\n"
        "property list uchar float texcoord\n"
        "end_header\n"
        "0 0 0\n"
        "100 0 0\n"
        "0 100 0\n"
        "3 0 1 2 2 100.0 0.5\n"
    )
    p_ply = tmp_path / "board.ply"
    # Underscore scalar float must fail.
    p_ply.write_text(ply_ref.replace("100 0 0", "1_0_0 0 0"), encoding="utf-8")
    assert (
        C.compare_file(ply_ref.encode(), str(p_ply), "board.ply", "/r", "/g")
        is not None
    )
    # Underscore list float must fail.
    p_ply.write_text(ply_ref.replace("100.0 0.5", "1_0_0.0 0.5"), encoding="utf-8")
    assert (
        C.compare_file(ply_ref.encode(), str(p_ply), "board.ply", "/r", "/g")
        is not None
    )
    # Valid exponent notation in both scalar and list floats must pass.
    p_ply.write_text(
        ply_ref.replace("100 0 0", "1e2 0 0").replace("100.0 0.5", "1.0e+2 5.0E-1"),
        encoding="utf-8",
    )
    assert C.compare_file(ply_ref.encode(), str(p_ply), "board.ply", "/r", "/g") is None


def test_aud03_odb_tgz_rejects_corrupt_header_and_trailing_garbage(tmp_path: Path):
    """AUD-03: ODB++ .tgz archive comparison must verify complete tar stream consumption
    with zero-only end blocks, rejecting corrupt headers and trailing nonzero data while
    preserving valid USTAR/PAX/GNU archives."""
    buf = io.BytesIO()
    with tarfile.open(mode="w", fileobj=buf) as t:
        for name in ("board/matrix/matrix", "board/steps/pcb/layers/top/features"):
            ti = tarfile.TarInfo(name)
            ti.size = 7
            t.addfile(ti, io.BytesIO(b"FEATURE"))
    valid_tar = buf.getvalue()
    valid_tgz = gzip.compress(valid_tar)

    p = tmp_path / "odb.tgz"
    # Probe #11: corrupt nonzero 512-byte header after expected members -> MUST FAIL.
    corrupt_tar = (
        valid_tar[:2048]
        + b"bad header"
        + b"\x00" * 502
        + valid_tar[512:1024]
        + valid_tar[2048:]
    )
    p.write_bytes(gzip.compress(corrupt_tar))
    assert C.compare_file(valid_tgz, str(p), "odb.tgz", "/r", "/g") is not None

    # Truncated tar missing mandatory 1024-byte zero trailer -> MUST FAIL.
    p.write_bytes(gzip.compress(valid_tar[:2048]))
    assert C.compare_file(valid_tgz, str(p), "odb.tgz", "/r", "/g") is not None

    # Nonzero garbage after two zero end blocks -> MUST FAIL.
    trailing_tar = valid_tar[:2048] + b"\x00" * 1024 + b"junk" + b"\x00" * 508
    p.write_bytes(gzip.compress(trailing_tar))
    assert C.compare_file(valid_tgz, str(p), "odb.tgz", "/r", "/g") is not None

    # Valid recompressed archives in PAX and GNU formats (including long names) -> MUST PASS.
    for fmt in (tarfile.PAX_FORMAT, tarfile.GNU_FORMAT):
        f_ref = io.BytesIO()
        f_got = io.BytesIO()
        long_name = "board/steps/pcb/layers/" + ("layer_" * 20) + "/features"
        for target_buf, mtime in ((f_ref, 1000), (f_got, 2000)):
            with tarfile.open(mode="w", fileobj=target_buf, format=fmt) as t:
                for name in ("board/matrix/matrix", long_name):
                    ti = tarfile.TarInfo(name)
                    ti.size = 7
                    ti.mtime = mtime
                    t.addfile(ti, io.BytesIO(b"FEATURE"))
        p.write_bytes(gzip.compress(f_got.getvalue(), mtime=999))
        assert (
            C.compare_file(
                gzip.compress(f_ref.getvalue(), mtime=1), str(p), "odb.tgz", "/r", "/g"
            )
            is None
        )


def test_aud04_footprint_local_groups_resolved_in_both_paths(tmp_path: Path):
    """AUD-04: Footprint-local `(group ... (members ...))` must resolve member targets
    (including nested groups) in both `compare_file` and `compare_board_invariants`,
    rejecting moved or dangling members while accepting UUID regeneration & reordering."""
    u = "11111111-1111-4111-8111-111111111111"
    v = "22222222-2222-4222-8222-222222222222"
    g = "33333333-3333-4333-8333-333333333333"
    g_outer = "44444444-4444-4444-8444-444444444444"
    dangling = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"

    base = (
        f'(kicad_pcb (version 20260101) (footprint "Test" (layer "F.Cu") (at 25 30) '
        f'(fp_line (start 0 0) (end 1 0) (layer "F.SilkS") (uuid "{u}")) '
        f'(fp_line (start 5 0) (end 6 0) (layer "F.SilkS") (uuid "{v}")) '
        f'(group "left" (uuid "{g}") (members "{u}")) '
        f'(group "outer" (uuid "{g_outer}") (members "{g}"))))'
    )
    p = tmp_path / "x.kicad_pcb"

    # Probe #8: moving group member from `u` to `v` or to dangling UUID MUST FAIL in BOTH paths.
    for bad_member in (v, dangling):
        bad = base.replace(f'(members "{u}")', f'(members "{bad_member}")')
        p.write_text(bad, encoding="utf-8")
        assert (
            C.compare_file(base.encode(), str(p), "x.kicad_pcb", "/r", "/g") is not None
        )
        assert C.compare_board_invariants(base, bad) is not None

    # Moving nested outer group to point to dangling or wrong member MUST FAIL in BOTH paths.
    bad_outer = base.replace(f'(members "{g}")', f'(members "{v}")')
    p.write_text(bad_outer, encoding="utf-8")
    assert C.compare_file(base.encode(), str(p), "x.kicad_pcb", "/r", "/g") is not None
    assert C.compare_board_invariants(base, bad_outer) is not None

    # Consistent UUID regeneration + child reordering inside the footprint MUST PASS in BOTH paths.
    u2 = "91111111-1111-4111-8111-111111111111"
    v2 = "92222222-2222-4222-8222-222222222222"
    g2 = "93333333-3333-4333-8333-333333333333"
    go2 = "94444444-4444-4444-8444-444444444444"
    reordered = (
        f'(kicad_pcb (version 20260101) (footprint "Test" (layer "F.Cu") (at 25 30) '
        f'(group "outer" (uuid "{go2}") (members "{g2}")) '
        f'(fp_line (start 5 0) (end 6 0) (layer "F.SilkS") (uuid "{v2}")) '
        f'(group "left" (uuid "{g2}") (members "{u2}")) '
        f'(fp_line (start 0 0) (end 1 0) (layer "F.SilkS") (uuid "{u2}"))))'
    )
    p.write_text(reordered, encoding="utf-8")
    assert C.compare_file(base.encode(), str(p), "x.kicad_pcb", "/r", "/g") is None
    assert C.compare_board_invariants(base, reordered) is None


def test_board_literal_uuid_text_is_never_masked_or_seeded(tmp_path: Path):
    """coverage/board-literal-masking: String-aware s-expression scanning must leave literal
    UUID-like text inside quoted strings (`gr_text`, `property`) intact while still masking
    genuinely regenerated item IDs."""
    u1 = "11111111-1111-4111-8111-111111111111"
    u2 = "22222222-2222-4222-8222-222222222222"
    lit1 = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    lit2 = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"

    pcb_a = (
        f"(kicad_pcb (version 20260101) "
        f'(gr_text "(uuid {lit1})" (at 10 20) (layer "F.SilkS") (uuid "{u1}")) '
        f'(gr_text "(priority 5) (uuid \\"<ID>\\")" (at 10 30) (layer "F.SilkS") (uuid "{u2}")))'
    )
    # Regenerating real item UUIDs passes; changing literal text UUID MUST FAIL!
    pcb_regen = pcb_a.replace(u1, "33333333-3333-4333-8333-333333333333").replace(
        u2, "44444444-4444-4444-8444-444444444444"
    )
    pcb_changed_literal = pcb_a.replace(lit1, lit2)

    p = tmp_path / "lit.kicad_pcb"
    p.write_text(pcb_regen, encoding="utf-8")
    assert C.compare_file(pcb_a.encode(), str(p), "lit.kicad_pcb", "/r", "/g") is None

    p.write_text(pcb_changed_literal, encoding="utf-8")
    assert (
        C.compare_file(pcb_a.encode(), str(p), "lit.kicad_pcb", "/r", "/g") is not None
    )

    # seed_ids and number_ids on schematics also ignore quoted literal `(uuid ...)` / `(path ...)`
    sch_a = (
        f'(kicad_sch (version 20231120) (uuid "{u1}") '
        f'(text "(uuid {lit1}) (path \\"/{lit1}\\")" (at 10 10 0) (uuid "{u2}")))'
    )
    sch_regen = sch_a.replace(u1, "55555555-5555-4555-8555-555555555555").replace(
        u2, "66666666-6666-4666-8666-666666666666"
    )
    sch_changed_literal = sch_a.replace(lit1, lit2)
    seeded: dict[str, str] = {}
    N.seed_ids(sch_a, seeded)
    assert lit1 not in seeded and u1 in seeded and u2 in seeded

    ps = tmp_path / "lit.kicad_sch"
    ps.write_text(sch_regen, encoding="utf-8")
    assert C.compare_file(sch_a.encode(), str(ps), "lit.kicad_sch", "/r", "/g") is None
    ps.write_text(sch_changed_literal, encoding="utf-8")
    assert (
        C.compare_file(sch_a.encode(), str(ps), "lit.kicad_sch", "/r", "/g") is not None
    )


def test_step_topology_bijection_rejects_collapsed_vertices_and_cycles():
    """coverage/step-topology & AUD-05: STEP comparison must enforce a true 1-to-1 entity
    bijection preserving ordered references, endpoint sharing, and cycle structure."""
    hdr = (
        "ISO-10303-21;\nHEADER;\n"
        "FILE_DESCRIPTION(('KiCad'),'2;1');\n"
        "FILE_NAME('b.step','2026-01-01T00:00:00',(''),(''),'','','');\n"
        "FILE_SCHEMA(('AUTOMOTIVE_DESIGN'));\nENDSEC;\nDATA;\n"
    )
    tail = "ENDSEC;\nEND-ISO-10303-21;\n"

    # 1. Two distinct coincident VERTEX_POINTs: EDGE_CURVE(#1, #2) vs EDGE_CURVE(#1, #1)
    edge_ref = (
        hdr
        + "#10=CARTESIAN_POINT('',(0.,0.,0.));\n"
        + "#1=VERTEX_POINT('',#10);\n"
        + "#2=VERTEX_POINT('',#10);\n"
        + "#3=LINE('',#10,#10);\n"
        + "#4=EDGE_CURVE('',#1,#2,#3,.T.);\n"
        + tail
    )
    edge_collapsed = edge_ref.replace(
        "EDGE_CURVE('',#1,#2,#3,.T.)", "EDGE_CURVE('',#1,#1,#3,.T.)"
    )
    assert M.compare_step(edge_ref, edge_collapsed) is not None

    # Pure renumbering of the valid edge passes.
    edge_renum = (
        hdr
        + "#99=CARTESIAN_POINT('',(0.,0.,0.));\n"
        + "#41=VERTEX_POINT('',#99);\n"
        + "#42=VERTEX_POINT('',#99);\n"
        + "#77=LINE('',#99,#99);\n"
        + "#88=EDGE_CURVE('',#42,#41,#77,.T.);\n"
        + tail
    )
    assert M.compare_step(edge_ref, edge_renum) is None

    # 2. AUD-05 probe: two VERTEX_LOOPs pointing to two distinct coincident vertices vs same vertex
    loop_ref = (
        hdr
        + "#10=CARTESIAN_POINT('',(1.,2.,3.));\n"
        + "#1=VERTEX_POINT('',#10);\n"
        + "#2=VERTEX_POINT('',#10);\n"
        + "#3=VERTEX_LOOP('',#1);\n"
        + "#4=VERTEX_LOOP('',#2);\n"
        + tail
    )
    loop_collapsed = loop_ref.replace(
        "#4=VERTEX_LOOP('',#2);", "#4=VERTEX_LOOP('',#1);"
    )
    assert M.compare_step(loop_ref, loop_collapsed) is not None

    # 3. Hard 1-WL-equivalent non-isomorphic cycle structure: two 2-cycles vs one 4-cycle
    two_2cycles = (
        hdr
        + "#1=NODE('',#2);\n#2=NODE('',#1);\n#3=NODE('',#4);\n#4=NODE('',#3);\n"
        + tail
    )
    one_4cycle = (
        hdr
        + "#1=NODE('',#2);\n#2=NODE('',#3);\n#3=NODE('',#4);\n#4=NODE('',#1);\n"
        + tail
    )
    assert M.compare_step(two_2cycles, one_4cycle) is not None
    # Renumbered two 2-cycles passes.
    two_2cycles_renum = (
        hdr
        + "#11=NODE('',#22);\n#22=NODE('',#11);\n#33=NODE('',#44);\n#44=NODE('',#33);\n"
        + tail
    )
    assert M.compare_step(two_2cycles, two_2cycles_renum) is None


def test_aud06_lock_warning_suppressed_only_on_stderr_for_valid_diagnostic():
    """AUD-06 & coverage/lock-diagnostics: Lock-file warning suppression applies ONLY on
    stderr when the reference stream itself exhibits the transient `Warning: Invalid lock
    file '...'` diagnostic (or `allow_lock_warning=True`); unexpected lock-file warnings or
    `Error:` lines on empty stderr MUST FAIL."""
    # Probe #4: arbitrary line starting with "Invalid lock file" fails on BOTH stdout and stderr.
    assert C.compare_stream("", "Invalid lock file extra\n", "/ref", "/got") is not None
    assert (
        C.compare_stream(
            "", "Invalid lock file extra\n", "/ref", "/got", stream="stderr"
        )
        is not None
    )

    real_warn = "12:34:56: Warning: Invalid lock file '/tmp/run/~proj.lck'.\n"
    err_line = "Error: Invalid lock file 'example.lck'.\n"
    # On clean empty stderr, unexpected Warning OR Error lock diagnostics MUST FAIL.
    assert C.compare_stream("", real_warn, "/ref", "/got", stream="stderr") is not None
    assert C.compare_stream("", err_line, "/ref", "/got", stream="stderr") is not None
    # Error: is NEVER stripped even when allow_lock_warning=True.
    assert (
        C.compare_stream(
            "",
            err_line,
            "/ref",
            "/got",
            stream="stderr",
            allow_lock_warning=True,
        )
        is not None
    )
    # On stdout, even the genuine lock warning format is NEVER suppressed.
    assert C.compare_stream(real_warn, "", "/ref", "/got", stream="stdout") is not None
    # On stderr when reference itself had the transient Warning, it IS suppressed.
    assert C.compare_stream(real_warn, "", "/ref", "/got", stream="stderr") is None
    assert (
        C.compare_stream(
            "Invalid lock file '/ref/~proj.lck'\nDone\n",
            "Done\n",
            "/ref",
            "/got",
            stream="stderr",
        )
        is None
    )


def test_runtime_lifecycle_detects_surviving_background_processes(
    tmp_path: Path, monkeypatch
):
    """coverage/runtime-lifecycle & coverage/missing-28: Surviving non-zombie processes under
    the isolated worker UID after normal command exit must fail the run (and still be cleaned
    up), while clean exits / reaped zombies pass."""
    from verifier.checks import test_pdf_semantics as PS

    # 1. detect_leftover_user_procs polls briefly and returns surviving PIDs, or [] when gone.
    calls = {"n": 0}

    def _always_alive(uid: int) -> list[int]:
        calls["n"] += 1
        return [42424]

    monkeypatch.setattr(R, "live_user_pids", _always_alive)
    assert R.detect_leftover_user_procs(10100, grace=0.06, poll_interval=0.02) == [
        42424
    ]
    assert calls["n"] >= 2

    # Exits during grace window -> returns [].
    dying_calls = {"n": 0}

    def _exits_quickly(uid: int) -> list[int]:
        dying_calls["n"] += 1
        return [42424] if dying_calls["n"] == 1 else []

    monkeypatch.setattr(R, "live_user_pids", _exits_quickly)
    assert R.detect_leftover_user_procs(10100, grace=0.1, poll_interval=0.01) == []

    # 2. recorded.Run + recorded.check records failure on surviving child and still calls kill_user.
    prog = tmp_path / "ok_cli.sh"
    prog.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
    prog.chmod(0o755)
    rec, _ = _make_record(tmp_path, ["version"], exit_code=0, stdout="ok\n")

    killed: list[int] = []
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr(R, "_chown_tree", lambda *a, **kw: None)
    monkeypatch.setattr(R, "kill_user", lambda uid: killed.append(uid))
    monkeypatch.setattr(R, "clean_user_temp", lambda uid: None)
    monkeypatch.setattr(R, "detect_leftover_user_procs", lambda uid: [99999])
    real_popen = subprocess.Popen

    def _popen_no_user(*a, **kw):
        kw.pop("user", None)
        kw.pop("group", None)
        kw.pop("extra_groups", None)
        return real_popen(*a, **kw)

    monkeypatch.setattr(subprocess, "Popen", _popen_no_user)
    run = R.Run(
        rec,
        R.Limits(env={"PATH": os.environ["PATH"]}, timeout=5.0, uid=10100, gid=10100),
        work_root=str(tmp_path),
        program=str(prog),
    )
    try:
        assert run.leftover_procs is True
        assert 10100 in killed
        res = R.check(run)
        assert all(v == "background process left running" for v in res.values())
    finally:
        run.close()

    # Reaped / no surviving process passes cleanly.
    monkeypatch.setattr(R, "detect_leftover_user_procs", lambda uid: [])
    run_ok = R.Run(
        rec,
        R.Limits(env={"PATH": os.environ["PATH"]}, timeout=5.0, uid=10100, gid=10100),
        work_root=str(tmp_path),
        program=str(prog),
    )
    try:
        assert run_ok.leftover_procs is False
        res_ok = R.check(run_ok)
        assert all(v is None for v in res_ok.values())
    finally:
        run_ok.close()

    # 3. test_pdf_semantics._run_candidate_export also flags surviving background processes.
    monkeypatch.setattr(R, "detect_leftover_user_procs", lambda uid: [88888])
    pdf_run = PS._run_candidate_export(
        str(prog),
        ["sch", "export", "pdf", "-o", "schematic.pdf", "pdf_sem.kicad_sch"],
        tmp_path,
        10100,
        10100,
        time.time() + 10.0,
    )
    assert (
        not pdf_run.timed_out
        and pdf_run.pdf_bytes is None
        and pdf_run.exec_err == "background process left running"
    )


def test_svg_alpha_comparison_and_paired_check(tmp_path: Path, monkeypatch):
    """coverage/svg-alpha: RGBA SVG comparison catches replacing a transparent background
    with opaque white (and vice versa), while keeping legacy 3-channel RGB pages working."""
    from verifier.checks import test_svg_alpha as SA

    bg_refs = SA._load_svg_reference_pages("svg_bg")
    nobg_refs = SA._load_svg_reference_pages("svg_nobg")

    # Identical RGBA fixtures pass on both white and dark composites.
    assert REN.compare_images(bg_refs[0], bg_refs[0]) is None
    assert REN.compare_images(nobg_refs[0], nobg_refs[0]) is None

    # Replacing transparent background with opaque white MUST FAIL.
    white_flat = REN.composite_rgba(nobg_refs[0], (255, 255, 255))
    opaque_white_rgba = np.concatenate(
        [white_flat, np.full((*white_flat.shape[:2], 1), 255, dtype=np.int16)], axis=-1
    )
    err_white = REN.compare_images(nobg_refs[0], opaque_white_rgba)
    assert err_white is not None and "transparency mismatch" in err_white

    # Swapping default opaque background and --no-background-color MUST FAIL in both directions.
    assert REN.compare_images(bg_refs[0], nobg_refs[0]) is not None
    assert REN.compare_images(nobg_refs[0], bg_refs[0]) is not None

    # Legacy 3-channel RGB PNGs still round-trip and compare cleanly (immutable dataset parity).
    rgb_bytes = REN.to_png(white_flat)
    loaded_rgb = REN.load_png(rgb_bytes)
    assert loaded_rgb.shape[-1] == 3
    assert REN.compare_images(loaded_rgb, loaded_rgb) is None

    # Paired test_svg_alpha check passes when candidate honors --no-background-color and fails
    # when candidate ignores --no-background-color (returns opaque background for both).
    def _make_svg_cli(ignore_nobg: bool) -> Path:
        app = tmp_path / f"svg_app_{ignore_nobg}"
        (app / "bin").mkdir(parents=True, exist_ok=True)
        cli = app / "bin" / "kicad-cli"
        cli.write_text(
            f"#!{sys.executable}\n"
            "import sys\nfrom pathlib import Path\n"
            "args = sys.argv[1:]\n"
            "out = Path(args[args.index('-o') + 1])\n"
            "out.mkdir(parents=True, exist_ok=True)\n"
            f"nobg = ('--no-background-color' in args) and (not {ignore_nobg!r})\n"
            "tag = 'NOBG' if nobg else 'BG'\n"
            "(out / 'pdf_sem.svg').write_text(f'<svg><!-- {tag}:1 --></svg>')\n"
            "(out / 'pdf_sem-SubSheet.svg').write_text(f'<svg><!-- {tag}:2 --></svg>')\n"
            "cwd = Path.cwd()\n"
            "print(f\"Plotted to '{cwd / out / 'pdf_sem.svg'}'.\")\n"
            "print(f\"Plotted to '{cwd / out / 'pdf_sem-SubSheet.svg'}'.\")\n"
            "print('Done.')\n",
            encoding="utf-8",
        )
        cli.chmod(0o755)
        return app

    def _mock_svg_pages(path: str, kind: str, **kw):
        assert kind == "svg" and kw.get("preserve_alpha") is True
        txt = Path(path).read_text(encoding="utf-8")
        refs = nobg_refs if "NOBG" in txt else bg_refs
        idx = 0 if ":1" in txt else 1
        return [refs[idx].copy()]

    monkeypatch.setattr(REN, "pages", _mock_svg_pages)
    work = tmp_path / "svg_work"
    work.mkdir()

    def _ctx(app: Path) -> VerificationContext:
        return VerificationContext(
            app=app,
            dataset=tmp_path,
            tests=(),
            output=tmp_path,
            uid=0,
            gid=0,
            workers=1,
            build_timeout=60.0,
            work=work,
        )

    res_ok = SA.test_svg_alpha(_ctx(_make_svg_cli(False)))
    assert res_ok.status == "passed" and res_ok.metrics["tests_passed"] == 2.0

    ctx_bad = _ctx(_make_svg_cli(True))
    res_bad = SA.test_svg_alpha(ctx_bad)
    assert res_bad.status == "failed" and res_bad.metrics["tests_passed"] == 1.0
    assert ctx_bad.outcomes["svg_alpha/default_background"]["render"][0] is True
    assert ctx_bad.outcomes["svg_alpha/no_background_color"]["render"][0] is False


def test_pdf_semantics_doc_js_wrapper_and_default_failure_isolation(
    tmp_path: Path, monkeypatch
):
    """Verify KiCad 10's document-level JS helper (`ShM` calling `app.popUpMenuEx.apply`) is
    accepted while inert helper wrappers are rejected, and that a failing default CLI
    invocation still passes the 4 working non-default PDF variants."""
    from verifier.checks import test_pdf_semantics as PS

    # 1. Document-level JS helper wrapper `ShM` calling `app.popUpMenuEx.apply(...)`
    def _build_pdf_with_doc_js(doc_js: bytes, r1_js: bytes, r2_js: bytes) -> bytes:
        objs: list[tuple[int, bytes]] = [
            (
                1,
                b"<< /Type /Catalog /Pages 2 0 R /Names << /JavaScript << /Names [(JSInit) << /S /JavaScript /JS ("
                + doc_js
                + b") >>] >> >> >>",
            ),
            (2, b"<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>"),
            (
                3,
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 842 595] /Annots [5 0 R 6 0 R] >>",
            ),
            (
                4,
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 842 595] /Annots [7 0 R 8 0 R] >>",
            ),
            (
                5,
                b"<< /Type /Annot /Subtype /Link /Rect [288 387 375 458] /Dest [4 0 R /FitB] >>",
            ),
            (
                6,
                b"<< /Type /Annot /Subtype /Link /Rect [170 414 190 438] /A << /S /JavaScript /JS ("
                + r1_js
                + b") >> >>",
            ),
            (
                7,
                b"<< /Type /Annot /Subtype /Link /Rect [125 434 145 439] /Dest [3 0 R /FitB] >>",
            ),
            (
                8,
                b"<< /Type /Annot /Subtype /Link /Rect [170 414 192 438] /A << /S /JavaScript /JS ("
                + r2_js
                + b") >> >>",
            ),
            (
                9,
                f"<< /Author ({PS.AUTHOR_VALUE}) /Subject ({PS.SUBJECT_VALUE}) >>".encode(),
            ),
        ]
        return _finalize_classic_pdf(objs, root=1, info=9)

    r1_call = (
        f'ShM([["Reference = R1"], ["Value = 10k"], '
        f'["Footprint = {PS.FOOTPRINT_VALUE}"], ["MPN = {PS.ROOT_MPN_VALUE}"]]);'
    ).encode()
    r2_call = (
        f'ShM([["Reference = R2"], ["Value = 4.7k"], '
        f'["Footprint = {PS.FOOTPRINT_VALUE}"], ["MPN = {PS.SUB_MPN_VALUE}"]]);'
    ).encode()
    kicad_shm = b"function ShM(a) { app.popUpMenuEx.apply(app, a); }"
    inert_shm = b"function ShM(a) { return a; }"

    pdf_kicad = _build_pdf_with_doc_js(kicad_shm, r1_call, r2_call)
    assert (
        PS.verify_pdf_semantics_info(
            PS.inspect_schematic_pdf(pdf_kicad), PS.PDF_SEMANTICS_CASES[0]
        )
        is None
    )

    pdf_inert = _build_pdf_with_doc_js(inert_shm, r1_call, r2_call)
    assert (
        PS.verify_pdf_semantics_info(
            PS.inspect_schematic_pdf(pdf_inert), PS.PDF_SEMANTICS_CASES[0]
        )
        is not None
    )

    # 2. Control that fails ONLY the default invocation still passes all 4 non-default variants.
    ref1, ref2 = PS._load_pdf_reference_pages()
    monkeypatch.setattr(REN, "pages", lambda p, k, **kw: [ref1.copy(), ref2.copy()])
    pdf_pool = tmp_path / "_pdf_pool_iso"
    pdf_pool.mkdir()
    pdf_manifest: dict[str, str] = {}
    for popups, links, meta, author, subject in (
        (False, True, True, PS.AUTHOR_VALUE, PS.SUBJECT_VALUE),
        (True, False, True, PS.AUTHOR_VALUE, PS.SUBJECT_VALUE),
        (True, True, False, PS.AUTHOR_VALUE, PS.SUBJECT_VALUE),
        (True, True, True, PS.OVERRIDE_AUTHOR_VALUE, PS.OVERRIDE_SUBJECT_VALUE),
    ):
        key = f"{int(popups)}{int(links)}{int(meta)}|{author}|{subject}"
        fp = pdf_pool / f"p_{len(pdf_manifest)}.pdf"
        fp.write_bytes(
            _build_schematic_semantics_pdf(
                include_popups=popups,
                include_links=links,
                include_metadata=meta,
                author=author,
                subject=subject,
            )
        )
        pdf_manifest[key] = str(fp)
    manifest_path = pdf_pool / "manifest.json"
    manifest_path.write_text(json.dumps(pdf_manifest), encoding="utf-8")

    app = tmp_path / "app_fail_default"
    (app / "bin").mkdir(parents=True, exist_ok=True)
    cli = app / "bin" / "kicad-cli"
    cli.write_text(
        f"#!{sys.executable}\n"
        "import json, shutil, sys\nfrom pathlib import Path\n"
        f"MANIFEST = json.loads(Path({str(manifest_path)!r}).read_text(encoding='utf-8'))\n"
        "args = sys.argv[1:]\n"
        "if not any(a.startswith('--exclude-pdf-') or a == '-D' for a in args):\n"
        "    sys.exit(2)\n"
        "out = args[args.index('-o') + 1]\n"
        "pro = json.loads(Path('pdf_sem.kicad_pro').read_text(encoding='utf-8'))\n"
        "tv = dict(pro.get('text_variables', {}))\n"
        "for i, a in enumerate(args):\n"
        "    if a == '-D' and i + 1 < len(args) and '=' in args[i + 1]:\n"
        "        k, v = args[i + 1].split('=', 1)\n"
        "        tv[k] = v\n"
        "key = f\"{int('--exclude-pdf-property-popups' not in args)}{int('--exclude-pdf-hierarchical-links' not in args)}{int('--exclude-pdf-metadata' not in args)}|{tv.get('AUTHOR', '')}|{tv.get('SUBJECT', '')}\"\n"
        "shutil.copyfile(MANIFEST[key], out)\n"
        "print(f\"Plotted to '{out}'.\")\n"
        "print('Done.')\n",
        encoding="utf-8",
    )
    cli.chmod(0o755)
    work = tmp_path / "pdf_work"
    work.mkdir()
    ctx = VerificationContext(
        app=app,
        dataset=tmp_path,
        tests=(),
        output=tmp_path,
        uid=0,
        gid=0,
        workers=1,
        build_timeout=60.0,
        work=work,
    )
    res = PS.test_pdf_semantics(ctx)
    assert res.status == "failed" and res.metrics["tests_passed"] == 4.0
    assert ctx.outcomes["pdf_semantics/default"]["exit"][0] is False
    for non_def in PS.PDF_SEMANTICS_CASES[1:]:
        assert all(ok for ok, _ in ctx.outcomes[non_def.record].values())


# ---------- v5-retest QA Regression Tests (AUD-08..10 & final coverage fixes) ----------


def test_aud08_3d_pdf_rejects_mismatched_or_missing_stream_length_and_bad_size():
    """AUD-08: 3D PDF comparison must enforce a resolvable nonnegative integer `/Length`
    matching the encoded stream boundary before `endstream`, and validate trailer `/Size`
    against active object numbers."""
    objs = (
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 400] /Resources << >> /Annots [4 0 R] >>",
        b"<< /Type /Annot /Subtype /3D /Rect [10 10 500 300] /3DD 5 0 R >>",
        b"<< /Type /3D /Subtype /U3D /Length 5 >>\nstream\nMODEL\nendstream",
    )
    body = bytearray(b"%PDF-1.7\n")
    xref = bytearray(b"xref\n0 6\n0000000000 65535 f \n")
    for idx, obj in enumerate(objs, 1):
        xref.extend(f"{len(body):010d} 00000 n \n".encode())
        body.extend(f"{idx} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref_off = len(body)
    ref = (
        bytes(body)
        + bytes(xref)
        + b"trailer\n<< /Root 1 0 R /Size 6 >>\n"
        + f"startxref\n{xref_off}\n%%EOF\n".encode()
    )
    assert M.is_3d_pdf(ref)
    assert M.compare_3d_pdf(ref, ref) is None

    # Probe #12 equal-width mutations preserving xref offsets:
    # 1. /Length 0 (declaring stream empty while MODEL sits before endstream) -> MUST FAIL.
    assert M.compare_3d_pdf(ref, ref.replace(b"/Length 5", b"/Length 0")) is not None
    # 2. Missing /Length completely -> MUST FAIL.
    assert M.compare_3d_pdf(ref, ref.replace(b"/Length 5", b"         ")) is not None
    # 3. Trailer /Size 1 smaller than active object numbers -> MUST FAIL.
    assert M.compare_3d_pdf(ref, ref.replace(b"/Size 6", b"/Size 1")) is not None

    # Valid CRLF stream ending and valid indirect /Length object -> MUST PASS.
    objs_ind = [
        (1, b"<< /Type /Catalog /Pages 2 0 R >>"),
        (2, b"<< /Type /Pages /Count 1 /Kids [3 0 R] >>"),
        (
            3,
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 400] /Resources << >> /Annots [4 0 R] >>",
        ),
        (4, b"<< /Type /Annot /Subtype /3D /Rect [10 10 500 300] /3DD 5 0 R >>"),
        (
            5,
            b"<< /Type /3D /Subtype /U3D /Length 6 0 R >>\r\nstream\r\nMODEL\r\nendstream",
        ),
        (6, b"5"),
    ]
    valid_indirect = _finalize_classic_pdf(objs_ind, root=1, version=b"1.7")
    assert M.compare_3d_pdf(ref, valid_indirect) is None

    # Indirect /Length pointing to wrong integer value -> MUST FAIL.
    bad_indirect = _finalize_classic_pdf(
        objs_ind[:-1] + [(6, b"0")], root=1, version=b"1.7"
    )
    assert M.compare_3d_pdf(ref, bad_indirect) is not None


def test_aud09_ascii_stl_and_ply_reject_unicode_digits(tmp_path: Path):
    """AUD-09: Non-ASCII Unicode digits (e.g. full-width `１００` or mixed `1０0`) must be
    rejected by ASCII STL and PLY numeric token validation."""
    stl_ref = (
        "solid board\n"
        "facet normal 0 0 1\n"
        "outer loop\n"
        "vertex 0 0 0\n"
        "vertex 100 0 0\n"
        "vertex 0 100 0\n"
        "endloop\n"
        "endfacet\n"
        "endsolid board\n"
    )
    p_stl = tmp_path / "uni.stl"
    for bad_num in ("１００", "1０0"):
        p_stl.write_text(stl_ref.replace("100", bad_num), encoding="utf-8")
        assert (
            C.compare_file(stl_ref.encode(), str(p_stl), "uni.stl", "/r", "/g")
            is not None
        )

    ply_ref = (
        "ply\n"
        "format ascii 1.0\n"
        "comment Unicode text OK: １００\n"
        "element vertex 3\n"
        "property float x\n"
        "property float y\n"
        "property float z\n"
        "element face 1\n"
        "property list uchar int vertex_indices\n"
        "end_header\n"
        "0 0 0\n"
        "100 0 0\n"
        "0 100 0\n"
        "3 0 1 2\n"
    )
    p_ply = tmp_path / "uni.ply"
    for bad_num in ("１００", "1０0"):
        p_ply.write_text(
            ply_ref.replace("\n100 0 0\n", f"\n{bad_num} 0 0\n"), encoding="utf-8"
        )
        assert (
            C.compare_file(ply_ref.encode(), str(p_ply), "uni.ply", "/r", "/g")
            is not None
        )


def test_aud10_glb_interleaved_strided_vertex_rounding():
    """AUD-10: GLB comparison must support `byteStride` interleaved float32 accessors
    (rounding within tolerance on float coordinates, rejecting material coordinate diffs
    and unrelated non-float interleaved byte mutations)."""

    def _make_interleaved_glb(pos_x1: float, tag_u32: int = 0x12345678) -> bytes:
        # 28-byte stride: POSITION (VEC3 float32 @0), NORMAL (VEC3 float32 @12), TAG (uint32 @24)
        verts = [
            ((0.0, 0.0, 0.0), (0.0, 0.0, 1.0), tag_u32),
            ((pos_x1, 0.0, 0.0), (0.0, 0.0, 1.0), tag_u32),
            ((0.0, 1.0, 0.0), (0.0, 0.0, 1.0), tag_u32),
        ]
        bin_chunk = b"".join(struct.pack("<3f3fI", *p, *n, t) for p, n, t in verts)
        js = {
            "asset": {"version": "2.0"},
            "buffers": [{"byteLength": len(bin_chunk)}],
            "bufferViews": [
                {
                    "buffer": 0,
                    "byteOffset": 0,
                    "byteLength": len(bin_chunk),
                    "byteStride": 28,
                }
            ],
            "accessors": [
                {
                    "bufferView": 0,
                    "byteOffset": 0,
                    "componentType": 5126,
                    "count": 3,
                    "type": "VEC3",
                },
                {
                    "bufferView": 0,
                    "byteOffset": 12,
                    "componentType": 5126,
                    "count": 3,
                    "type": "VEC3",
                },
            ],
        }
        js_bytes = json.dumps(js).encode("utf-8")
        while len(js_bytes) % 4:
            js_bytes += b" "
        total = 12 + 8 + len(js_bytes) + 8 + len(bin_chunk)
        return (
            b"glTF"
            + struct.pack("<II", 2, total)
            + struct.pack("<I4s", len(js_bytes), b"JSON")
            + js_bytes
            + struct.pack("<I4s", len(bin_chunk), b"BIN\0")
            + bin_chunk
        )

    ref = _make_interleaved_glb(1.0)
    # 1 float32 ULP rounding step -> MUST PASS.
    one_ulp = _make_interleaved_glb(1.0000001192092896)
    assert M.compare_glb(ref, one_ulp) is None
    # Material coordinate shift -> MUST FAIL.
    shifted = _make_interleaved_glb(1.01)
    assert M.compare_glb(ref, shifted) is not None
    # Mutating unrelated uint32 interleaved bytes -> MUST FAIL.
    bad_tag = _make_interleaved_glb(1.0, tag_u32=0xDEADBEEF)
    assert M.compare_glb(ref, bad_tag) is not None


def test_unscoped_render_progress_rejected_on_non_render_commands():
    """coverage/unscoped-progress: `Rendering: ... %` must ONLY be stripped when the
    reference stream itself contains a valid 0..100 % progress line (never on empty stderr,
    `pcb render --help`, failed `pcb render`, or unrelated commands), and percentages > 100
    must never be stripped."""
    # Empty reference stream -> MUST FAIL even for `pcb render` stderr, help, or other commands.
    for argv in (
        None,
        ["version"],
        ["sch", "erc", "a.kicad_sch"],
        ["pcb", "render", "--help"],
        ["pcb", "render", "-o", "out.png", "board.kicad_pcb"],
    ):
        assert (
            C.compare_stream(
                "", "Rendering: 87 %\n", "/ref", "/got", stream="stderr", argv=argv
            )
            is not None
        )

    # Percentages > 100 must NOT be stripped even when reference has valid progress lines.
    assert (
        C.compare_stream(
            "Rendering: 100 %\nDone\n",
            "Rendering: 150 %\nDone\n",
            "/ref",
            "/got",
            stream="stdout",
            argv=["pcb", "render", "-o", "out.png", "board.kicad_pcb"],
        )
        is not None
    )

    # Reference stream containing valid 0..100 % progress line -> variable progress count passes.
    assert (
        C.compare_stream(
            "Rendering: 100 %\nDone\n",
            "Rendering: 0 %\nRendering: 50 %\nRendering: 100 %\nDone\n",
            "/ref",
            "/got",
            stream="stdout",
            argv=["pcb", "render", "-o", "out.png", "board.kicad_pcb"],
        )
        is None
    )


def test_pdf_hit_targets_tight_geometry_and_page_transforms():
    """coverage/pdf-hit-targets: Moving an R1 popup into blank space at (51, 49) mm,
    shrinking it to a 1x1 pt dot, or bloating it far outside R1 must fail even when
    the rendered page image is unchanged; valid `/CropBox` and `/Rotate` transforms pass."""
    from verifier.checks import test_pdf_semantics as PS

    def _pdf_with_rects(
        *,
        r1_rect: str = "[170 414 191 438]",
        r2_rect: str = "[170 414 192 438]",
        sub_rect: str = "[288 387 375 458]",
        siga_rect: str = "[125 434 145 440]",
        p1_extra: str = "",
        p1_mediabox: str = "[0 0 842 595]",
    ) -> bytes:
        objs = [
            (1, b"<< /Type /Catalog /Pages 2 0 R >>"),
            (2, b"<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>"),
            (
                3,
                f"<< /Type /Page /Parent 2 0 R /MediaBox {p1_mediabox} {p1_extra}/Annots [5 0 R 6 0 R] >>".encode(),
            ),
            (
                4,
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 842 595] /Annots [7 0 R 8 0 R] >>",
            ),
            (
                5,
                f"<< /Type /Annot /Subtype /Link /Rect {sub_rect} /Dest [4 0 R /FitB] >>".encode(),
            ),
            (
                6,
                f"<< /Type /Annot /Subtype /Link /Rect {r1_rect} /A << /S /JavaScript /JS (app.popUpMenuEx('Reference = R1', 'Value = 10k', 'Footprint = {PS.FOOTPRINT_VALUE}', 'MPN = {PS.ROOT_MPN_VALUE}');) >> >>".encode(),
            ),
            (
                7,
                f"<< /Type /Annot /Subtype /Link /Rect {siga_rect} /Dest [3 0 R /FitB] >>".encode(),
            ),
            (
                8,
                f"<< /Type /Annot /Subtype /Link /Rect {r2_rect} /A << /S /JavaScript /JS (app.popUpMenuEx('Reference = R2', 'Value = 4.7k', 'Footprint = {PS.FOOTPRINT_VALUE}', 'MPN = {PS.SUB_MPN_VALUE}');) >> >>".encode(),
            ),
            (
                9,
                f"<< /Author ({PS.AUTHOR_VALUE}) /Subject ({PS.SUBJECT_VALUE}) >>".encode(),
            ),
        ]
        return _finalize_classic_pdf(objs, root=1, info=9)

    case0 = PS.PDF_SEMANTICS_CASES[0]
    # Baseline exact KiCad hit targets pass.
    assert (
        PS.verify_pdf_semantics_info(PS.inspect_schematic_pdf(_pdf_with_rects()), case0)
        is None
    )

    # Blank-space R1 popup at (51, 49) mm -> (144.6 pt, 456.4 pt) -> MUST FAIL!
    pdf_blank_r1 = _pdf_with_rects(r1_rect="[142 453 148 459]")
    assert (
        PS.verify_pdf_semantics_info(PS.inspect_schematic_pdf(pdf_blank_r1), case0)
        is not None
    )

    # Tiny 1x1 pt dot inside R1's corner -> MUST FAIL!
    pdf_tiny_r1 = _pdf_with_rects(r1_rect="[170 414 171 415]")
    assert (
        PS.verify_pdf_semantics_info(PS.inspect_schematic_pdf(pdf_tiny_r1), case0)
        is not None
    )

    # Bloated oversized box around R1 -> MUST FAIL!
    pdf_huge_r1 = _pdf_with_rects(r1_rect="[100 350 260 500]")
    assert (
        PS.verify_pdf_semantics_info(PS.inspect_schematic_pdf(pdf_huge_r1), case0)
        is not None
    )

    # Off-target SubSheet link and off-target SIG_A link -> MUST FAIL!
    assert (
        PS.verify_pdf_semantics_info(
            PS.inspect_schematic_pdf(_pdf_with_rects(sub_rect="[373 456 440 500]")),
            case0,
        )
        is not None
    )
    assert (
        PS.verify_pdf_semantics_info(
            PS.inspect_schematic_pdf(_pdf_with_rects(siga_rect="[90 420 115 445]")),
            case0,
        )
        is not None
    )

    # /CropBox + /Rotate 180 transform: inverted coordinates in user space map back to exact targets!
    # With MediaBox [0 0 942 695], CropBox [50 50 892 645], Rotate 180:
    # u_crop = 1 - nx, v_crop = 1 - ny => x = 50 + (1 - nx)*842, y = 50 + (1 - ny)*595.
    def _rot180_crop(nx0, ny0, nx1, ny1):
        return f"[{50 + (1 - nx1) * 842:.2f} {50 + (1 - ny1) * 595:.2f} {50 + (1 - nx0) * 842:.2f} {50 + (1 - ny0) * 595:.2f}]"

    pdf_rot = _pdf_with_rects(
        p1_mediabox="[0 0 942 695]",
        p1_extra="/CropBox [50 50 892 645] /Rotate 180 ",
        sub_rect=_rot180_crop(*PS._REF_P1_SUBSHEET_RECT),
        r1_rect=_rot180_crop(*PS._REF_P1_R1_RECT),
    )
    assert (
        PS.verify_pdf_semantics_info(PS.inspect_schematic_pdf(pdf_rot), case0) is None
    )


def test_dedicated_export_stream_and_file_delta_parity(tmp_path: Path, monkeypatch):
    """coverage/dedicated-export-parity: Both `test_pdf_semantics` and `test_svg_alpha`
    must enforce stdout/stderr parity and exact project file deltas (rejecting extra stderr
    diagnostics, wrong stdout, unwanted extra files, or deleting `sub.kicad_sch`)."""
    from verifier.checks import test_pdf_semantics as PS
    from verifier.checks import test_svg_alpha as SA

    ref1, ref2 = PS._load_pdf_reference_pages()
    bg_refs = SA._load_svg_reference_pages("svg_bg")
    nobg_refs = SA._load_svg_reference_pages("svg_nobg")

    pdf_pool = tmp_path / "_pdf_pool_parity"
    pdf_pool.mkdir()
    pdf_manifest: dict[str, str] = {}
    for popups, links, meta, author, subject in (
        (True, True, True, PS.AUTHOR_VALUE, PS.SUBJECT_VALUE),
        (False, True, True, PS.AUTHOR_VALUE, PS.SUBJECT_VALUE),
        (True, False, True, PS.AUTHOR_VALUE, PS.SUBJECT_VALUE),
        (True, True, False, PS.AUTHOR_VALUE, PS.SUBJECT_VALUE),
        (True, True, True, PS.OVERRIDE_AUTHOR_VALUE, PS.OVERRIDE_SUBJECT_VALUE),
    ):
        key = f"{int(popups)}{int(links)}{int(meta)}|{author}|{subject}"
        fp = pdf_pool / f"p_{len(pdf_manifest)}.pdf"
        fp.write_bytes(
            _build_schematic_semantics_pdf(
                include_popups=popups,
                include_links=links,
                include_metadata=meta,
                author=author,
                subject=subject,
            )
        )
        pdf_manifest[key] = str(fp)
    manifest_path = pdf_pool / "manifest.json"
    manifest_path.write_text(json.dumps(pdf_manifest), encoding="utf-8")

    def _make_pdf_mutated_cli(defect: str) -> Path:
        app = tmp_path / f"pdf_defect_{defect}"
        (app / "bin").mkdir(parents=True, exist_ok=True)
        cli = app / "bin" / "kicad-cli"
        extra_code = {
            "stderr": "sys.stderr.write('unexpected warning\\n')\n",
            "stdout": "print('extra line')\n",
            "extra_file": "Path('stray.txt').write_text('junk')\n",
            "delete_sub": "Path('sub.kicad_sch').unlink()\n",
            "modify_input": "Path('pdf_sem.kicad_pro').write_text('{}')\n",
        }[defect]
        cli.write_text(
            f"#!{sys.executable}\n"
            "import json, shutil, sys\nfrom pathlib import Path\n"
            f"MANIFEST = json.loads(Path({str(manifest_path)!r}).read_text(encoding='utf-8'))\n"
            "args = sys.argv[1:]\n"
            "out = args[args.index('-o') + 1]\n"
            "pro = json.loads(Path('pdf_sem.kicad_pro').read_text(encoding='utf-8'))\n"
            "tv = dict(pro.get('text_variables', {}))\n"
            "for i, a in enumerate(args):\n"
            "    if a == '-D' and i + 1 < len(args) and '=' in args[i + 1]:\n"
            "        k, v = args[i + 1].split('=', 1)\n"
            "        tv[k] = v\n"
            "key = f\"{int('--exclude-pdf-property-popups' not in args)}{int('--exclude-pdf-hierarchical-links' not in args)}{int('--exclude-pdf-metadata' not in args)}|{tv.get('AUTHOR', '')}|{tv.get('SUBJECT', '')}\"\n"
            "shutil.copyfile(MANIFEST[key], out)\n"
            "print(f\"Plotted to '{out}'.\")\n"
            "print('Done.')\n" + extra_code,
            encoding="utf-8",
        )
        cli.chmod(0o755)
        return app

    work = tmp_path / "parity_work"
    work.mkdir()
    monkeypatch.setattr(REN, "pages", lambda p, k, **kw: [ref1.copy(), ref2.copy()])
    for defect, expected_key in (
        ("stderr", "stderr"),
        ("stdout", "stdout"),
        ("extra_file", "files"),
        ("delete_sub", "files"),
        ("modify_input", "files"),
    ):
        ctx = VerificationContext(
            app=_make_pdf_mutated_cli(defect),
            dataset=tmp_path,
            tests=(),
            output=tmp_path,
            uid=0,
            gid=0,
            workers=1,
            build_timeout=60.0,
            work=work,
        )
        res = PS.test_pdf_semantics(ctx)
        assert res.status == "failed" and res.metrics["tests_passed"] == 0.0
        assert ctx.outcomes["pdf_semantics/default"][expected_key][0] is False

    # Same negative controls on `test_svg_alpha`
    def _make_svg_mutated_cli(defect: str) -> Path:
        app = tmp_path / f"svg_defect_{defect}"
        (app / "bin").mkdir(parents=True, exist_ok=True)
        cli = app / "bin" / "kicad-cli"
        extra_code = {
            "stderr": "sys.stderr.write('unexpected svg warning\\n')\n",
            "stdout": "print('extra svg stdout')\n",
            "extra_file": "(out / 'extra.svg').write_text('<svg/>')\n",
            "delete_sub": "Path('sub.kicad_sch').unlink()\n",
        }[defect]
        cli.write_text(
            f"#!{sys.executable}\n"
            "import sys\nfrom pathlib import Path\n"
            "args = sys.argv[1:]\n"
            "out = Path(args[args.index('-o') + 1])\n"
            "out.mkdir(parents=True, exist_ok=True)\n"
            "tag = 'NOBG' if '--no-background-color' in args else 'BG'\n"
            "(out / 'pdf_sem.svg').write_text(f'<svg><!-- {tag}:1 --></svg>')\n"
            "(out / 'pdf_sem-SubSheet.svg').write_text(f'<svg><!-- {tag}:2 --></svg>')\n"
            "cwd = Path.cwd()\n"
            "print(f\"Plotted to '{cwd / out / 'pdf_sem.svg'}'.\")\n"
            "print(f\"Plotted to '{cwd / out / 'pdf_sem-SubSheet.svg'}'.\")\n"
            "print('Done.')\n" + extra_code,
            encoding="utf-8",
        )
        cli.chmod(0o755)
        return app

    def _mock_svg_pages(path: str, kind: str, **kw):
        txt = Path(path).read_text(encoding="utf-8")
        refs = nobg_refs if "NOBG" in txt else bg_refs
        return [refs[0 if ":1" in txt else 1].copy()]

    monkeypatch.setattr(REN, "pages", _mock_svg_pages)
    for defect, expected_key in (
        ("stderr", "stderr"),
        ("stdout", "stdout"),
        ("extra_file", "files"),
        ("delete_sub", "files"),
    ):
        ctx = VerificationContext(
            app=_make_svg_mutated_cli(defect),
            dataset=tmp_path,
            tests=(),
            output=tmp_path,
            uid=0,
            gid=0,
            workers=1,
            build_timeout=60.0,
            work=work,
        )
        res = SA.test_svg_alpha(ctx)
        assert res.status == "failed" and res.metrics["tests_passed"] == 0.0
        assert ctx.outcomes["svg_alpha/default_background"][expected_key][0] is False


# ---------- v5-final QA Regression Tests (AUD-11..13, lock-diagnostics, pdf-popup-content) ----------


def test_aud11_png_container_truncation_and_crc_validation(tmp_path: Path):
    """AUD-11: PNG comparison must reject missing IEND (12-byte truncation), truncated IDAT
    (20-byte truncation), and corrupt IDAT CRC before pixel comparison."""
    from PIL import Image

    p = tmp_path / "render.png"
    Image.linear_gradient("L").convert("RGB").save(p)
    ref = p.read_bytes()
    assert C.compare_file(ref, str(p), "render.png", "/ref", "/run") is None

    # 12-byte truncation (missing IEND), 20-byte truncation (truncated IDAT), 50-byte truncation.
    for cut in (12, 20, 50):
        p.write_bytes(ref[: len(ref) - cut])
        assert C.compare_file(ref, str(p), "render.png", "/ref", "/run") is not None

    # Corrupt IDAT CRC (flip last byte of first IDAT chunk's 4-byte CRC).
    idat_pos = ref.find(b"IDAT")
    assert idat_pos >= 4
    idat_len = struct.unpack_from(">I", ref, idat_pos - 4)[0]
    crc_last = idat_pos + 4 + idat_len + 3
    bad_crc = bytearray(ref)
    bad_crc[crc_last] ^= 0xFF
    p.write_bytes(bytes(bad_crc))
    assert C.compare_file(ref, str(p), "render.png", "/ref", "/run") is not None


def test_aud12_image_exif_orientation_transposed_before_comparison(tmp_path: Path):
    """AUD-12: EXIF orientation must be applied to both images before comparing displayed
    dimensions and pixels, rejecting metadata-only rotations (orient 3 & 6) while accepting
    inverse pixel rotation paired with compensating EXIF orientation."""
    from PIL import Image

    # Non-square asymmetric gradient so both orientation 3 (180°) and 6 (90° CW) are observable.
    im = Image.linear_gradient("L").resize((120, 80)).convert("RGB")
    p_jpg = tmp_path / "board.jpg"
    im.save(p_jpg, quality=95)
    ref_jpg = p_jpg.read_bytes()

    # EXIF orientation 3 (180° displayed rotation) on unrotated pixels -> MUST FAIL.
    ex3 = Image.Exif()
    ex3[274] = 3
    im.save(p_jpg, quality=95, exif=ex3)
    assert C.compare_file(ref_jpg, str(p_jpg), "board.jpg", "/ref", "/run") is not None

    # EXIF orientation 6 (90° CW displayed rotation -> swaps 120x80 to 80x120) -> MUST FAIL.
    ex6 = Image.Exif()
    ex6[274] = 6
    im.save(p_jpg, quality=95, exif=ex6)
    err6 = C.compare_file(ref_jpg, str(p_jpg), "board.jpg", "/ref", "/run")
    assert err6 is not None and "120x80" in err6

    # Baked 180° pixel rotation without EXIF -> MUST FAIL.
    im.rotate(180).save(p_jpg, quality=95)
    assert C.compare_file(ref_jpg, str(p_jpg), "board.jpg", "/ref", "/run") is not None

    # Inverse 180° pixel rotation WITH compensating EXIF orientation 3 -> displays identically -> PASS!
    im.rotate(180).save(p_jpg, quality=95, exif=ex3)
    assert C.compare_file(ref_jpg, str(p_jpg), "board.jpg", "/ref", "/run") is None

    # Same EXIF orientation 3 check on PNG container too!
    p_png = tmp_path / "board.png"
    im.save(p_png)
    ref_png = p_png.read_bytes()
    im.save(p_png, exif=ex3)
    assert C.compare_file(ref_png, str(p_png), "board.png", "/ref", "/run") is not None
    im.rotate(180).save(p_png, exif=ex3)
    assert C.compare_file(ref_png, str(p_png), "board.png", "/ref", "/run") is None


def test_pdf_popup_content_exact_fields_and_dedicated_lock_errors(
    tmp_path: Path, monkeypatch
):
    """coverage/pdf-popup-content & coverage/lock-diagnostics:
    1. Reject swapped R1/R2 popups, combined both-MPNs popups, missing Reference/Value/Footprint,
       and remaining value-only ('Value: 10k') popups under `--exclude-pdf-property-popups`.
    2. Reject `'Error: Invalid lock file ...'` on dedicated PDF and SVG stderr checks."""
    from verifier.checks import test_pdf_semantics as PS
    from verifier.checks import test_svg_alpha as SA

    def _pdf_with_popups(r1_js: str | None, r2_js: str | None) -> bytes:
        objs: list[tuple[int, bytes]] = [
            (1, b"<< /Type /Catalog /Pages 2 0 R >>"),
            (2, b"<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>"),
        ]
        p1_annots = ["5 0 R"]
        p2_annots = ["6 0 R"]
        objs.append(
            (
                5,
                b"<< /Type /Annot /Subtype /Link /Rect [288 387 375 458] /Dest [4 0 R /FitB] >>",
            )
        )
        objs.append(
            (
                6,
                b"<< /Type /Annot /Subtype /Link /Rect [125 434 145 440] /Dest [3 0 R /FitB] >>",
            )
        )
        nxt = 7
        if r1_js is not None:
            objs.append(
                (
                    nxt,
                    f"<< /Type /Annot /Subtype /Link /Rect [170 414 191 438] /A << /S /JavaScript /JS ({r1_js}) >> >>".encode(),
                )
            )
            p1_annots.append(f"{nxt} 0 R")
            nxt += 1
        if r2_js is not None:
            objs.append(
                (
                    nxt,
                    f"<< /Type /Annot /Subtype /Link /Rect [170 414 192 438] /A << /S /JavaScript /JS ({r2_js}) >> >>".encode(),
                )
            )
            p2_annots.append(f"{nxt} 0 R")
            nxt += 1
        objs.append(
            (
                3,
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 842 595] /Annots [{' '.join(p1_annots)}] >>".encode(),
            )
        )
        objs.append(
            (
                4,
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 842 595] /Annots [{' '.join(p2_annots)}] >>".encode(),
            )
        )
        objs.append(
            (
                nxt,
                f"<< /Author ({PS.AUTHOR_VALUE}) /Subject ({PS.SUBJECT_VALUE}) >>".encode(),
            )
        )
        return _finalize_classic_pdf(objs, root=1, info=nxt)

    r1_good = (
        f"app.popUpMenu('Reference = R1', 'Value = 10k', "
        f"'Footprint = {PS.FOOTPRINT_VALUE}', 'MPN = {PS.ROOT_MPN_VALUE}');"
    )
    r2_good = (
        f"app.popUpMenu('Reference = R2', 'Value = 4.7k', "
        f"'Footprint = {PS.FOOTPRINT_VALUE}', 'MPN = {PS.SUB_MPN_VALUE}');"
    )
    case_def = PS.PDF_SEMANTICS_CASES[0]
    case_no_pop = PS.PDF_SEMANTICS_CASES[1]

    # Exact per-component properties pass.
    assert (
        PS.verify_pdf_semantics_info(
            PS.inspect_schematic_pdf(_pdf_with_popups(r1_good, r2_good)), case_def
        )
        is None
    )

    # Swapped R1 and R2 popups -> MUST FAIL.
    assert (
        PS.verify_pdf_semantics_info(
            PS.inspect_schematic_pdf(_pdf_with_popups(r2_good, r1_good)), case_def
        )
        is not None
    )

    # Combined popup containing both MPNs -> MUST FAIL.
    combined = (
        f"app.popUpMenu('Reference = R1', 'Value = 10k', "
        f"'Footprint = {PS.FOOTPRINT_VALUE}', 'MPN = {PS.ROOT_MPN_VALUE}', "
        f"'MPN = {PS.SUB_MPN_VALUE}');"
    )
    assert (
        PS.verify_pdf_semantics_info(
            PS.inspect_schematic_pdf(_pdf_with_popups(combined, combined)), case_def
        )
        is not None
    )

    # MPN-only popup missing Reference/Value/Footprint -> MUST FAIL.
    mpn_only_1 = f"app.popUpMenu('MPN = {PS.ROOT_MPN_VALUE}');"
    mpn_only_2 = f"app.popUpMenu('MPN = {PS.SUB_MPN_VALUE}');"
    assert (
        PS.verify_pdf_semantics_info(
            PS.inspect_schematic_pdf(_pdf_with_popups(mpn_only_1, mpn_only_2)), case_def
        )
        is not None
    )

    # Remaining value-only popup ('Value: 10k') under --exclude-pdf-property-popups -> MUST FAIL.
    val_only = "app.popUpMenu('Value: 10k');"
    assert (
        PS.verify_pdf_semantics_info(
            PS.inspect_schematic_pdf(_pdf_with_popups(val_only, None)), case_no_pop
        )
        is not None
    )

    # Dedicated PDF/SVG stderr checks must reject 'Error: Invalid lock file ...' AND 'Warning: Invalid lock file ...'.
    for bad_stderr in (
        "Error: Invalid lock file 'example.lck'.\n",
        "12:34:56: Warning: Invalid lock file '/tmp/~a.lck'.\n",
    ):
        _, err_pdf = PS._check_export_streams(
            PS.EXPECTED_PDF_STDOUT,
            PS.EXPECTED_PDF_STDERR,
            PS.EXPECTED_PDF_STDOUT.encode(),
            bad_stderr.encode(),
            False,
            False,
            "/run",
            "/home",
            ["sch", "export", "pdf", "-o", "schematic.pdf", "pdf_sem.kicad_sch"],
        )
        assert err_pdf is not None
        _, err_svg = PS._check_export_streams(
            SA.EXPECTED_SVG_STDOUT,
            SA.EXPECTED_SVG_STDERR,
            SA.EXPECTED_SVG_STDOUT.replace("/ref", "/run").encode(),
            bad_stderr.encode(),
            False,
            False,
            "/run",
            "/home",
            ["sch", "export", "svg", "-o", "svg_out", "pdf_sem.kicad_sch"],
        )
        assert err_svg is not None


def test_aud13_json_decimal_exact_numeric_equivalence():
    """AUD-13: JSON comparison must use exact Decimal arithmetic for fractional numbers
    (avoiding binary float64 rounding collisions and underflow to zero)."""
    assert (
        C.compare_json('{"n": 9007199254740993}', '{"n": 9007199254740993.0}') is None
    )
    assert (
        C.compare_json('{"n": 9007199254740992}', '{"n": 9007199254740993.0}')
        is not None
    )
    assert C.compare_json('{"n": 0}', '{"n": 1e-999}') is not None
    assert C.compare_json('{"n": 1}', '{"n": 1.00000000000000001}') is not None
    assert C.compare_json('{"n": 1}', '{"n": 1.000}') is None
    assert C.compare_json('{"b": true}', '{"b": 1}') is not None
    assert C.compare_json('{"b": false}', '{"b": 0.0}') is not None


def test_aud14_render_antialiasing_redistribution_passes_and_negatives_fail():
    """AUD-14: Equivalent stroke geometry redistributed across adjacent pixels by subpixel
    antialiasing (BOX, LANCZOS, 0.6/0.4 roll on 1-3 px strokes and real PDF pages) MUST
    PASS, while broken, missing, dimmed, or shifted-by-2px strokes MUST FAIL."""
    from PIL import Image, ImageDraw
    from verifier.checks import test_pdf_semantics as PS

    # Probe #22: 4000x3000 10px horizontal lines resized to 400x300 with NEAREST vs BOX/LANCZOS
    im = Image.new("RGB", (4000, 3000), "white")
    d = ImageDraw.Draw(im)
    for y in range(20, 280, 10):
        d.rectangle((200, (y - 0.4) * 10, 3799, (y + 0.6) * 10 - 1), fill="black")
    near = np.asarray(im.resize((400, 300), Image.Resampling.NEAREST), np.int16)
    for mode in (
        Image.Resampling.NEAREST,
        Image.Resampling.BOX,
        Image.Resampling.LANCZOS,
    ):
        cand = np.asarray(im.resize((400, 300), mode), np.int16)
        assert REN.compare_images(near, cand) is None

    # Probe #21: 0.4-pixel ink-preserving redistribution on 1-3 px strokes MUST PASS;
    # 50% dimming, missing 12px segment, and 2px shift MUST FAIL.
    for width in (1, 2, 3):
        ref = np.full((120, 200, 3), 255, dtype=np.int16)
        for y in (20, 50, 80):
            ref[y : y + width, 20:180] = (0, 0, 0)
        aa_cand = np.rint(0.6 * ref + 0.4 * np.roll(ref, 1, axis=0)).astype(np.int16)
        assert REN.compare_images(ref, aa_cand) is None

        dim_cand = np.rint(0.5 * ref + 0.5 * 255).astype(np.int16)
        assert REN.compare_images(ref, dim_cand) is not None

    ref1 = np.full((120, 200, 3), 255, dtype=np.int16)
    for y in (20, 50, 80):
        ref1[y, 20:180] = (0, 0, 0)
    missing_seg = ref1.copy()
    missing_seg[50, 80:92] = 255
    assert REN.compare_images(ref1, missing_seg) is not None

    shift2 = np.roll(ref1, 2, axis=0)
    assert REN.compare_images(ref1, shift2) is not None

    # Probe #25: 0.6*a + 0.4*roll(a, 1) on BOTH supplied PDF reference pages MUST PASS.
    for page in PS._load_pdf_reference_pages():
        rolled_h = np.rint(0.6 * page + 0.4 * np.roll(page, 1, axis=1)).astype(np.int16)
        rolled_v = np.rint(0.6 * page + 0.4 * np.roll(page, 1, axis=0)).astype(np.int16)
        assert REN.compare_images(page, rolled_h) is None
        assert REN.compare_images(page, rolled_v) is None


def test_aud15_render_foreground_stroke_palette_shift_rejected():
    """AUD-15: Coherent palette/hue shifts on schematic strokes (dark red -> near-gray or
    orange, or global +(0, +64, -64) shift) MUST FAIL on BOTH supplied PDF reference pages,
    while legitimate 1-px shifts and subpixel antialiasing MUST PASS."""
    from verifier.checks import test_pdf_semantics as PS

    for page in PS._load_pdf_reference_pages():
        bg = REN._background(page)
        red_mask = (page == (132, 0, 0)).all(2)
        assert int(red_mask.sum()) > 5000

        # Unchanged and 1-px shifted controls MUST PASS.
        assert REN.compare_images(page, page.copy()) is None
        assert REN.compare_images(page, np.roll(page, 1, axis=1)) is None

        # Probe #19: dark red -> near-gray (72, 60, 60), orange (192, 60, 0), blue (0, 0, 255)
        for bad_rgb in ((72, 60, 60), (192, 60, 0), (0, 0, 255)):
            mut = page.copy()
            mut[red_mask] = bad_rgb
            assert REN.compare_images(page, mut) is not None

        # Probe #17: shift every non-background pixel by (0, +64, -64) clipped to [0, 255]
        mut17 = page.copy()
        non_bg = (page != bg).any(2)
        mut17[non_bg] = np.clip(
            mut17[non_bg] + np.array([0, 64, -64], dtype=np.int16), 0, 255
        )
        assert REN.compare_images(page, mut17) is not None


def test_pdf_js_payload_escape_decoding_and_displayed_only_extraction():
    """coverage/pdf-js-payload: JS string escapes (\\n, \\x0a, \\u000a) must decode into
    actual characters/newlines, and only displayed text (alert message, popUpMenuEx cName /
    oSubMenu, ShM label column 0) may be extracted — never cReturn or unrelated fields."""
    from verifier.checks import test_pdf_semantics as PS

    case_default = PS.PDF_SEMANTICS_CASES[0]

    def _pdf_with_js_streams(js1: str, js2: str, doc_js: str | None = None) -> bytes:
        # Use PDF stream objects for /JS so backslashes reach _tokenize_js verbatim!
        objs: list[tuple[int, bytes]] = [
            (
                1,
                b"<< /Type /Catalog /Pages 2 0 R"
                + (
                    b" /Names << /JavaScript << /Names [(helper) 11 0 R] >> >>"
                    if doc_js
                    else b""
                )
                + b" >>",
            ),
            (2, b"<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>"),
            (
                3,
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 842 595] /Annots [5 0 R 7 0 R] >>",
            ),
            (
                4,
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 842 595] /Annots [6 0 R 8 0 R] >>",
            ),
            (
                5,
                b"<< /Type /Annot /Subtype /Link /Rect [288 387 375 458] /Dest [4 0 R /FitB] >>",
            ),
            (
                6,
                b"<< /Type /Annot /Subtype /Link /Rect [125 434 145 440] /Dest [3 0 R /FitB] >>",
            ),
            (
                7,
                b"<< /Type /Annot /Subtype /Link /Rect [170 414 191 438] /A << /S /JavaScript /JS 9 0 R >> >>",
            ),
            (
                8,
                b"<< /Type /Annot /Subtype /Link /Rect [170 414 192 438] /A << /S /JavaScript /JS 10 0 R >> >>",
            ),
            (
                9,
                f"<< /Length {len(js1.encode())} >>\nstream\n{js1}\nendstream".encode(),
            ),
            (
                10,
                f"<< /Length {len(js2.encode())} >>\nstream\n{js2}\nendstream".encode(),
            ),
        ]
        nxt = 11
        if doc_js:
            objs.append(
                (
                    nxt,
                    f"<< /Length {len(doc_js.encode())} >>\nstream\n{doc_js}\nendstream".encode(),
                )
            )
            nxt += 1
        objs.append(
            (
                nxt,
                f"<< /Author ({case_default.expected_author}) /Subject ({case_default.expected_subject}) >>".encode(),
            )
        )
        return _finalize_classic_pdf(objs, root=1, info=nxt)

    # 1. Positive: single multiline app.alert with escaped \n, \x0a, \u000a -> MUST PASS.
    alert_r1 = (
        'app.alert("Reference: R1\\nValue: 10k\\x0a'
        f'Footprint: {PS.FOOTPRINT_VALUE}\\u000aMPN: {PS.ROOT_MPN_VALUE}");'
    )
    alert_r2 = (
        'app.alert("Reference: R2\\n" + "Value: 4.7k\\n'
        f'Footprint: {PS.FOOTPRINT_VALUE}\\nMPN: {PS.SUB_MPN_VALUE}");'
    )
    assert (
        PS.verify_pdf_semantics_info(
            PS.inspect_schematic_pdf(_pdf_with_js_streams(alert_r1, alert_r2)),
            case_default,
        )
        is None
    )

    # 2. Positive: popUpMenuEx with visible cName + nested oSubMenu -> MUST PASS.
    menu_r1 = (
        "app.popUpMenuEx("
        '{cName: "Reference = R1", cReturn: "ignored"}, '
        '{cName: "Value = 10k"}, '
        '{cName: "Details", oSubMenu: ['
        f'{{cName: "Footprint = {PS.FOOTPRINT_VALUE}"}}, '
        f'{{cName: "MPN = {PS.ROOT_MPN_VALUE}"}}]'
        "});"
    )
    menu_r2 = (
        "app.popUpMenuEx("
        '{cName: "Reference = R2", cReturn: "ignored"}, '
        '{cName: "Value = 4.7k"}, '
        f'{{cName: "Footprint = {PS.FOOTPRINT_VALUE}"}}, '
        f'{{cName: "MPN = {PS.SUB_MPN_VALUE}"}});'
    )
    assert (
        PS.verify_pdf_semantics_info(
            PS.inspect_schematic_pdf(_pdf_with_js_streams(menu_r1, menu_r2)),
            case_default,
        )
        is None
    )

    # 3. Negative: popUpMenuEx with unrelated visible cName and properties ONLY in cReturn -> MUST FAIL.
    creturn_r1 = (
        'app.popUpMenuEx({cName: "Click me", cReturn: '
        f'"Reference = R1\\nValue = 10k\\nFootprint = {PS.FOOTPRINT_VALUE}\\nMPN = {PS.ROOT_MPN_VALUE}"}});'
    )
    creturn_r2 = (
        'app.popUpMenuEx({cName: "Click me", cReturn: '
        f'"Reference = R2\\nValue = 4.7k\\nFootprint = {PS.FOOTPRINT_VALUE}\\nMPN = {PS.SUB_MPN_VALUE}"}});'
    )
    assert (
        PS.verify_pdf_semantics_info(
            PS.inspect_schematic_pdf(_pdf_with_js_streams(creturn_r1, creturn_r2)),
            case_default,
        )
        is not None
    )

    # 4. Negative: app.alert with properties ONLY in non-message 4th argument -> MUST FAIL.
    title_only_r1 = (
        'app.alert("Click", 3, 0, '
        f'"Reference: R1\\nValue: 10k\\nFootprint: {PS.FOOTPRINT_VALUE}\\nMPN: {PS.ROOT_MPN_VALUE}");'
    )
    assert (
        PS.verify_pdf_semantics_info(
            PS.inspect_schematic_pdf(_pdf_with_js_streams(title_only_r1, alert_r2)),
            case_default,
        )
        is not None
    )

    # 5. Negative: KiCad ShM 2D table with properties ONLY in return column [1] -> MUST FAIL.
    shm_def = "function ShM(a) { app.popUpMenuEx.apply(app, a); }"
    shm_ret_r1 = (
        f'ShM([["Click", "Reference = R1\\nValue = 10k\\n'
        f'Footprint = {PS.FOOTPRINT_VALUE}\\nMPN = {PS.ROOT_MPN_VALUE}"]]);'
    )
    shm_ok_r2 = (
        f'ShM([["Reference = R2"], ["Value = 4.7k"], '
        f'["Footprint = {PS.FOOTPRINT_VALUE}"], ["MPN = {PS.SUB_MPN_VALUE}"]]);'
    )
    assert (
        PS.verify_pdf_semantics_info(
            PS.inspect_schematic_pdf(
                _pdf_with_js_streams(shm_ret_r1, shm_ok_r2, doc_js=shm_def)
            ),
            case_default,
        )
        is not None
    )


def test_project_file_delta_catches_history_locks_and_extra_sidecars(
    tmp_path: Path, monkeypatch
):
    """coverage/project-file-delta: Complete project snapshots must reject extra `.history`
    files, leftover lock files (`~*.lck`), `fp-info-cache`, and unrelated `.kicad_prl` files
    in dedicated PDF/SVG fixtures (and `.history`/`~*.lck` in recorded replays), while
    allowing real KiCad's demonstrated `pdf_sem.kicad_prl` sidecar."""
    from verifier.checks import test_pdf_semantics as PS
    from verifier.checks import test_svg_alpha as SA

    # 1. `recorded.tree` (even with ignore_transient=True) MUST NOT hide `.history` or `~*.lck`.
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / ".history").mkdir()
    (proj / ".history" / "unrelated.txt").write_text("stray", encoding="utf-8")
    (proj / "~proj.lck").write_text("lock", encoding="utf-8")
    (proj / "fp-info-cache").write_text("cache", encoding="utf-8")
    (proj / "proj.kicad_prl").write_text("{}", encoding="utf-8")

    snap_replay = R.tree(str(proj))
    assert ".history/unrelated.txt" in snap_replay
    assert "~proj.lck" in snap_replay

    snap_full = R.tree(str(proj), ignore_transient=False)
    assert set(snap_full) == {
        ".history/unrelated.txt",
        "~proj.lck",
        "fp-info-cache",
        "proj.kicad_prl",
    }

    # 2. Dedicated SVG export: `.history/unrelated.txt`, `~pdf_sem.lck`, `fp-info-cache`,
    #    and `other.kicad_prl` MUST FAIL `files`, while `pdf_sem.kicad_prl` MUST PASS.
    for extra_rel, should_pass in (
        (".history/unrelated.txt", False),
        ("~pdf_sem.lck", False),
        ("fp-info-cache", False),
        ("other.kicad_prl", False),
        ("pdf_sem.kicad_prl", True),
    ):
        script = tmp_path / f"svg_extra_{extra_rel.replace('/', '_')}.sh"
        script.write_text(
            "#!/bin/sh\n"
            'mkdir -p svg_out "$(dirname ' + repr(extra_rel) + ')"\n'
            'echo \'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"/>\' > svg_out/pdf_sem.svg\n'
            'echo \'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"/>\' > svg_out/pdf_sem-SubSheet.svg\n'
            f'printf "x" > {extra_rel!r}\n'
            "echo \"Plotted to '$PWD/svg_out/pdf_sem.svg'.\"\n"
            "echo \"Plotted to '$PWD/svg_out/pdf_sem-SubSheet.svg'.\"\n"
            'echo "Done."\n',
            encoding="utf-8",
        )
        script.chmod(0o755)
        run = SA._run_svg_export(
            str(script),
            ["sch", "export", "svg", "-o", "svg_out", "pdf_sem.kicad_sch"],
            tmp_path,
            None,
            None,
            time.time() + 10.0,
        )
        if should_pass:
            assert run.files_err is None, (
                f"expected pass for {extra_rel}, got {run.files_err}"
            )
        else:
            assert run.files_err is not None and extra_rel in run.files_err, (
                f"expected failure mentioning {extra_rel}, got {run.files_err!r}"
            )

    # 3. Dedicated PDF export: `.history/unrelated.txt` and `~pdf_sem.lck` MUST FAIL `files`.
    for extra_rel in (".history/unrelated.txt", "~pdf_sem.lck"):
        script = tmp_path / f"pdf_extra_{extra_rel.replace('/', '_')}.sh"
        script.write_text(
            "#!/bin/sh\n"
            'mkdir -p "$(dirname ' + repr(extra_rel) + ')"\n'
            'printf "%PDF-1.4\\n%%EOF\\n" > schematic.pdf\n'
            f'printf "x" > {extra_rel!r}\n',
            encoding="utf-8",
        )
        script.chmod(0o755)
        run = PS._run_candidate_export(
            str(script),
            ["sch", "export", "pdf", "-o", "schematic.pdf", "pdf_sem.kicad_sch"],
            tmp_path,
            None,
            None,
            time.time() + 10.0,
        )
        assert run.files_err is not None and extra_rel in run.files_err


def test_aud16_16bit_grayscale_png_scaling_and_transparency():
    """AUD-16: 16-bit grayscale PNGs must scale 0..65535 -> 0..255 (preserving 16-bit
    transparency) rather than clipping values > 255 to 255."""
    from PIL import Image

    def _to_png(im: Image.Image, **kwargs) -> bytes:
        buf = io.BytesIO()
        im.save(buf, format="PNG", **kwargs)
        return buf.getvalue()

    # Probe #12: 8-bit RGB gradient vs scaled 16-bit grayscale gradient MUST PASS.
    grad8 = np.tile(np.arange(256, dtype=np.uint8), (32, 1))
    rgb8 = np.stack([grad8, grad8, grad8], axis=-1)
    ref_png = _to_png(Image.fromarray(rgb8, mode="RGB"))
    scaled16_png = _to_png(Image.fromarray(grad8.astype(np.uint16) * 257))
    assert M.compare_image(ref_png, scaled16_png) is None

    # Unscaled dark 16-bit image (white encoded as 255 instead of 65535) MUST FAIL.
    dark16_png = _to_png(Image.fromarray(grad8.astype(np.uint16)))
    assert M.compare_image(ref_png, dark16_png) is not None

    # 16-bit grayscale transparency preserved at 16-bit precision before scaling:
    # value 500 transparent vs value 501 opaque (both scale to ~1.95 in 8-bit).
    arr16 = np.full((16, 16), 501, dtype=np.uint16)
    arr16[:, :8] = 500
    t16_png = _to_png(Image.fromarray(arr16), transparency=500)
    rgba_ref = np.full((16, 16, 4), (2, 2, 2, 255), dtype=np.uint8)
    rgba_ref[:, :8, 3] = 0
    assert (
        M.compare_image(_to_png(Image.fromarray(rgba_ref, mode="RGBA")), t16_png)
        is None
    )


def test_aud17_icc_color_profile_converted_to_srgb():
    """AUD-17: Embedded ICC profiles (e.g. linear RGB vs sRGB) must be converted to display
    sRGB before comparing PNG and JPEG pixels while preserving alpha separately."""
    from PIL import Image, ImageCms

    srgb_prof = ImageCms.createProfile("sRGB")
    srgb_bytes = ImageCms.ImageCmsProfile(srgb_prof).tobytes()

    # Build a synthetic linear-gamma RGB ICC profile by swapping sRGB's tone curves or
    # using Pillow's built-in LAB/XYZ -> sRGB profile transform if available; construct
    # a minimal valid sRGB-primaries gamma-1.0 ICC profile directly.
    def _make_linear_rgb_icc() -> bytes:
        # Derive linear-gamma profile by replacing rTRC/gTRC/bTRC in Pillow's sRGB profile
        # with a 1-entry curv tag of gamma=1.0 (u8Fixed8Number 0x0100 -> 1.0).
        raw = bytearray(srgb_bytes)
        n_tags = int.from_bytes(raw[128:132], "big")
        curv_gamma1 = b"curv\x00\x00\x00\x00\x00\x00\x00\x01\x01\x00\x00\x00"
        for i in range(n_tags):
            off = 132 + i * 12
            sig = bytes(raw[off : off + 4])
            if sig in (b"rTRC", b"gTRC", b"bTRC"):
                tag_off = len(raw)
                raw += curv_gamma1
                raw[off + 4 : off + 8] = tag_off.to_bytes(4, "big")
                raw[off + 8 : off + 12] = (14).to_bytes(4, "big")
        raw[0:4] = len(raw).to_bytes(4, "big")
        return bytes(raw)

    lin_bytes = _make_linear_rgb_icc()
    # Sanity check: Pillow ImageCms converts (32, 96, 48) in linear RGB to much brighter sRGB.
    arr = np.full((32, 32, 3), (32, 96, 48), dtype=np.uint8)
    im_raw = Image.fromarray(arr, mode="RGB")
    im_converted = ImageCms.profileToProfile(
        im_raw,
        ImageCms.ImageCmsProfile(io.BytesIO(lin_bytes)),
        srgb_prof,
        outputMode="RGB",
    )
    assert im_converted is not None
    assert abs(int(np.asarray(im_converted)[0, 0, 1]) - 96) > 40

    for fmt in ("PNG", "JPEG"):
        buf_srgb = io.BytesIO()
        im_raw.save(buf_srgb, format=fmt, icc_profile=srgb_bytes)
        buf_lin = io.BytesIO()
        im_raw.save(buf_lin, format=fmt, icc_profile=lin_bytes)
        buf_equiv = io.BytesIO()
        im_converted.save(buf_equiv, format=fmt, icc_profile=srgb_bytes)

        # Same raw bytes with different ICC profiles display different colors -> MUST FAIL.
        assert M.compare_image(buf_srgb.getvalue(), buf_lin.getvalue()) is not None
        # Linear-tagged image vs pre-converted sRGB image display identical colors -> MUST PASS.
        assert M.compare_image(buf_equiv.getvalue(), buf_lin.getvalue()) is None


def test_aud14_diagonal_arc_and_bidirectional_aa_symmetry():
    """AUD-14: Diagonal strokes, arcs, stroke-drawn labels, and 0.4-px shifts on both
    supplied PDF reference pages must pass symmetrically across NEAREST, BOX, and LANCZOS
    in both forward `(a, b)` and reverse `(b, a)` directions."""
    from PIL import Image, ImageDraw
    from verifier.checks import test_pdf_semantics as PS

    # Probe #24: diagonal (132, 0, 0) strokes across NEAREST (0), BOX (4), LANCZOS (1)
    im = Image.new("RGB", (4000, 3000), "white")
    d = ImageDraw.Draw(im)
    for i in range(10):
        d.line((200, i * 200 + 200, 3800, i * 200 + 950), fill=(132, 0, 0), width=10)
    a, b, c = (np.asarray(im.resize((400, 300), f), np.int16) for f in (0, 4, 1))
    for x, y in ((a, b), (b, a), (a, c), (c, a), (b, c), (c, b)):
        assert REN.compare_images(x, y) is None

    # Curved arcs across NEAREST / BOX / LANCZOS in both directions
    im_arc = Image.new("RGB", (4000, 3000), "white")
    d_arc = ImageDraw.Draw(im_arc)
    for r in range(200, 1200, 200):
        d_arc.ellipse(
            (2000 - r, 1500 - r, 2000 + r, 1500 + r), outline=(132, 0, 0), width=10
        )
    a2, b2, c2 = (np.asarray(im_arc.resize((400, 300), f), np.int16) for f in (0, 4, 1))
    for x, y in ((a2, b2), (b2, a2), (a2, c2), (c2, a2)):
        assert REN.compare_images(x, y) is None

    # Stroke-drawn label glyphs across NEAREST / BOX / LANCZOS in both directions
    im_lbl = Image.new("RGB", (4000, 3000), "white")
    d_lbl = ImageDraw.Draw(im_lbl)
    for row in range(10):
        y0 = 200 + row * 240
        for col in range(8):
            x0 = 200 + col * 220
            d_lbl.rectangle(
                (x0, y0, x0 + 120, y0 + 140), outline=(0, 100, 100), width=10
            )
            d_lbl.line((x0, y0, x0 + 120, y0 + 140), fill=(0, 100, 100), width=10)
    a3, b3, c3 = (np.asarray(im_lbl.resize((400, 300), f), np.int16) for f in (0, 4, 1))
    for x, y in ((a3, b3), (b3, a3), (a3, c3), (c3, a3)):
        assert REN.compare_images(x, y) is None

    # Probe #18: 0.6*a + 0.4*roll(a, 1) on BOTH supplied PDF pages in BOTH directions
    for page in PS._load_pdf_reference_pages():
        rolled_h = np.rint(0.6 * page + 0.4 * np.roll(page, 1, axis=1)).astype(np.int16)
        rolled_v = np.rint(0.6 * page + 0.4 * np.roll(page, 1, axis=0)).astype(np.int16)
        assert REN.compare_images(page, rolled_h) is None
        assert REN.compare_images(rolled_h, page) is None
        assert REN.compare_images(page, rolled_v) is None
        assert REN.compare_images(rolled_v, page) is None


def test_aud15_subset_and_edge_side_stroke_recoloring_rejected():
    """AUD-15: A minority of unchanged samples must NEVER conceal majority stroke recoloring
    (Probe #31 2/3 checkerboard subset) or AA edge-side recoloring (Probe #14) in either
    forward `(a, b)` or reverse `(b, a)` comparison directions."""
    from verifier.checks import test_pdf_semantics as PS

    for page in PS._load_pdf_reference_pages():
        bg = REN._background(page)
        red_mask = (page == (132, 0, 0)).all(2)
        yy, xx = np.indices(red_mask.shape)

        # Probe #31: 2/3 of dark-red pixels recolored to near-gray (72, 60, 60) -> MUST FAIL both ways.
        subset_mut = page.copy()
        subset_mut[red_mask & ((xx + yy) % 3 != 0)] = (72, 60, 60)
        assert REN.compare_images(page, subset_mut) is not None
        assert REN.compare_images(subset_mut, page) is not None

        # Probe #14: recoloring the dominant side of AA red edges across multiple blends -> MUST FAIL both ways.
        is_bg = REN._diff(page, bg) <= REN.COLOR_TOL
        one_side = red_mask & (np.roll(is_bg, 1, axis=1) | np.roll(is_bg, 1, axis=0))
        for w_fg in (1.0, 0.75, 0.6):
            edge_mut = page.copy()
            edge_mut[one_side] = np.rint(
                w_fg * np.array([72, 60, 60]) + (1.0 - w_fg) * bg
            ).astype(np.int16)
            assert REN.compare_images(page, edge_mut) is not None
            assert REN.compare_images(edge_mut, page) is not None


def test_aud18_svg_outer_border_alpha_rounding():
    """AUD-18: Fractional canvas-edge alpha rounding on the outermost 1-pixel border of an
    opaque-background SVG raster must pass, while true `--no-background-color` transparency
    and clipped foreground marks at the edge must still fail."""
    from verifier.checks import test_svg_alpha as SA

    for bg_page, nobg_page in zip(
        SA._load_svg_reference_pages("svg_bg"),
        SA._load_svg_reference_pages("svg_nobg"),
        strict=True,
    ):
        ext = bg_page.copy()
        ext[-1, :] = ext[-2, :]
        ext[:, -1] = ext[:, -2]
        assert REN.compare_images(bg_page, ext) is None
        assert REN.compare_images(ext, bg_page) is None
        assert REN.compare_images(bg_page, nobg_page) is not None


def test_aud14_schematic_labels_across_sampling_methods():
    """AUD-14 (Probe #30): Identical schematic text labels rendered with NEAREST, BOX, and
    LANCZOS must pass in all 6 comparison directions across multiple font sizes."""
    from PIL import Image, ImageDraw

    for font_size in (120, 125, 130, 145, 160, 180):
        im = Image.new("RGB", (3500, 2000), "white")
        d = ImageDraw.Draw(im)
        for i in range(8):
            d.text(
                (150, 100 + i * 230),
                f"R{i} 10k GND +3V3 U{i} CLK",
                fill=(132, 0, 0),
                font_size=font_size,
            )
        a, b, c = (np.asarray(im.resize((350, 200), f), np.int16) for f in (0, 4, 1))
        for x, y in ((a, b), (b, a), (a, c), (c, a), (b, c), (c, b)):
            assert REN.compare_images(x, y) is None


def test_aud19_global_contrast_and_alpha_conservation():
    """AUD-19 (Probe #26): Removing 1/3 of all ink contrast (`0.67 * (a - bg)`) on PDF pages
    or 1/3 of all opacity (`0.67 * alpha`) on transparent SVG pages MUST FAIL in both
    directions, while subpixel redistribution and 2px -> 1px stroke thinning still PASS."""
    from verifier.checks import test_pdf_semantics as PS
    from verifier.checks import test_svg_alpha as SA

    for page in PS._load_pdf_reference_pages():
        bg = REN._background(page)
        faded = np.rint(bg + 0.67 * (page - bg)).astype(np.int16)
        assert REN.compare_images(page, faded) is not None
        assert REN.compare_images(faded, page) is not None

    for sp in SA._load_svg_reference_pages("svg_nobg"):
        faded_a = sp.copy()
        faded_a[..., 3] = np.rint(0.67 * sp[..., 3])
        assert REN.compare_images(sp, faded_a) is not None
        assert REN.compare_images(faded_a, sp) is not None


def test_aud20_repeated_label_value_substitutions_rejected():
    """AUD-20 (Probe #32): Substituted resistor values (`10k` vs `15k`, `10k` vs `18k`, and
    value removal) on both supplied PDF reference pages MUST FAIL in both directions, while
    identical `10k` labels across NEAREST vs BOX sampling MUST PASS."""
    from PIL import Image, ImageDraw
    from verifier.checks import test_pdf_semantics as PS

    for page in PS._load_pdf_reference_pages():

        def _with_labels(
            val: str, filt: int = 4, base: np.ndarray = page
        ) -> np.ndarray:
            im = Image.new("RGB", (3000, 4000), (245, 244, 239))
            d = ImageDraw.Draw(im)
            for i in range(10):
                d.text(
                    (150, 100 + i * 350),
                    f"R{i} {val}",
                    fill=(132, 0, 0),
                    font_size=180,
                )
            out = base.copy()
            out[100:500, 700:1000] = np.asarray(im.resize((300, 400), filt), np.int16)
            return out

        p10_box = _with_labels("10k", 4)
        p10_near = _with_labels("10k", 0)
        p15_box = _with_labels("15k", 4)
        p18_box = _with_labels("18k", 4)
        p_blank = _with_labels("", 4)

        assert REN.compare_images(p10_box, p10_near) is None
        assert REN.compare_images(p10_near, p10_box) is None
        for bad in (p15_box, p18_box, p_blank):
            assert REN.compare_images(p10_box, bad) is not None
            assert REN.compare_images(bad, p10_box) is not None


def test_codex_r2_to_r1_label_substitution_rejected_on_all_fixtures():
    """Blind Codex blocker: replacing `R2` with `R1` on page 2 (`225:234, 248:270`) MUST
    FAIL in both directions across all 3 render fixtures (`pdf_semantics`, `svg_bg`, `svg_nobg`)."""
    from verifier.checks import test_pdf_semantics as PS
    from verifier.checks import test_svg_alpha as SA

    p1, p2 = PS._load_pdf_reference_pages()
    r2_pdf = p2.copy()
    r2_pdf[225:234, 248:270] = p1[225:234, 248:270]
    assert REN.compare_images(p2, r2_pdf) is not None
    assert REN.compare_images(r2_pdf, p2) is not None

    for pref in ("svg_bg", "svg_nobg"):
        s1, s2 = SA._load_svg_reference_pages(pref)
        s2_mut = s2.copy()
        s2_mut[225:234, 248:270] = s1[225:234, 248:270]
        assert REN.compare_images(s2, s2_mut) is not None
        assert REN.compare_images(s2_mut, s2) is not None


def test_aud14_probe8_size125_labels_on_pdf_page_passes():
    """AUD-14 (Probe #8): Identical size-125 text embedded on the PDF reference page must
    pass across NEAREST, BOX, and LANCZOS in all directions."""
    from PIL import Image, ImageDraw
    from verifier.checks import test_pdf_semantics as PS

    p1 = PS._load_pdf_reference_pages()[0]

    def _mk(filt: int) -> np.ndarray:
        im = Image.new("RGB", (3000, 4000), (245, 244, 239))
        d = ImageDraw.Draw(im)
        for i in range(10):
            d.text((150, 100 + i * 350), f"R{i} 10k", fill=(132, 0, 0), font_size=125)
        out = p1.copy()
        out[100:500, 700:1000] = np.asarray(im.resize((300, 400), filt), np.int16)
        return out

    a, b, c = _mk(0), _mk(4), _mk(1)
    for x, y in ((a, b), (b, a), (a, c), (c, a), (b, c), (c, b)):
        assert REN.compare_images(x, y) is None


def test_aud20_probe10_ordinary_font_sizes_and_1m_rejected():
    """AUD-20 (Probe #10): Repeated resistor-value substitutions at ordinary font sizes
    (`(120, '15k')`, `(180, '19k')`, `(100, '1M')`) on both supplied PDF reference pages
    MUST FAIL in both directions."""
    from PIL import Image, ImageDraw
    from verifier.checks import test_pdf_semantics as PS

    for page in PS._load_pdf_reference_pages():

        def _mk(val: str, size: int, base: np.ndarray = page) -> np.ndarray:
            im = Image.new("RGB", (3000, 4000), (245, 244, 239))
            d = ImageDraw.Draw(im)
            for i in range(10):
                d.text(
                    (150, 100 + i * 350),
                    f"R{i} {val}",
                    fill=(132, 0, 0),
                    font_size=size,
                )
            out = base.copy()
            out[100:500, 700:1000] = np.asarray(im.resize((300, 400), 4), np.int16)
            return out

        for size, bad_val in ((120, "15k"), (180, "19k"), (100, "1M")):
            ref_lbl = _mk("10k", size)
            bad_lbl = _mk(bad_val, size)
            assert REN.compare_images(ref_lbl, bad_lbl) is not None
            assert REN.compare_images(bad_lbl, ref_lbl) is not None


def test_aud21_dashed_green_wires_broken_continuity_rejected():
    """AUD-21 (Probe #16): Breaking continuous green schematic wires into dashed segments
    (`period=18` on page 1, `period=10` on page 2) MUST FAIL in both directions while
    0.4 px redistribution and 1 px shifts of the intact pages still PASS."""
    from verifier.checks import test_pdf_semantics as PS

    p1, p2 = PS._load_pdf_reference_pages()
    for page, period in ((p1, 18), (p2, 10)):
        mask = (page == (0, 150, 0)).all(2)
        _, xx = np.indices(mask.shape)
        dashed = page.copy()
        dashed[mask & (xx % period < 3)] = REN._background(page)
        assert REN.compare_images(page, dashed) is not None
        assert REN.compare_images(dashed, page) is not None
        rolled = np.rint(0.6 * page + 0.4 * np.roll(page, 1, axis=1)).astype(np.int16)
        assert REN.compare_images(page, rolled) is None
        assert REN.compare_images(rolled, page) is None


def test_aud001_drc_erc_json_type_aware_numeric_sort_key():
    """AUD-001 (Probe #13/#16): DRC/ERC JSON violation and item sorting must treat equal
    integer and float/Decimal coordinates (`100` vs `100.0`) identically relative to
    fractional neighbors (`100.25`), while keeping booleans distinct from numbers."""
    import uuid as _uuid

    vs = []
    for i in range(40):
        items = [
            {
                "description": "Track (GND) on F.Cu, length 2.0000 mm",
                "pos": {"x": float(80 + i), "y": float(y)},
                "uuid": str(_uuid.UUID(int=1000 + i * 2 + j)),
            }
            for j, y in enumerate((100, 100.25))
        ]
        vs.append(
            {
                "type": "clearance",
                "severity": "error",
                "description": "Clearance violation (clearance 0.2000 mm; actual 0.1000 mm)",
                "items": items,
            }
        )
    a = json.dumps(
        {"source": "demo.kicad_pcb", "coordinate_units": "mm", "violations": vs}
    ).encode()
    b = a.replace(b"100.0}", b"100}")
    assert C._compare_bytes(a, b, "report.json", "/ref", "/got", None, None) is None

    # Reordered items and violations with mixed int/float spellings MUST also pass.
    vs_rev = [dict(v, items=list(reversed(v["items"]))) for v in reversed(vs)]
    b_rev = (
        json.dumps(
            {
                "source": "demo.kicad_pcb",
                "coordinate_units": "mm",
                "violations": vs_rev,
            }
        )
        .encode()
        .replace(b"100.0}", b"100}")
    )
    assert C._compare_bytes(a, b_rev, "report.json", "/ref", "/got", None, None) is None

    # Booleans must stay distinct from integers/floats in both sort keys and diffs.
    assert C._json_sort_key(True) != C._json_sort_key(1)
    assert C._json_sort_key(False) != C._json_sort_key(0)
    assert C._json_sort_key(100) == C._json_sort_key(100.0) < C._json_sort_key(100.25)
    c_bool = json.dumps(
        {
            "source": "demo.kicad_pcb",
            "coordinate_units": "mm",
            "violations": [dict(vs[0], flag=True)],
        }
    ).encode()
    c_int = json.dumps(
        {
            "source": "demo.kicad_pcb",
            "coordinate_units": "mm",
            "violations": [dict(vs[0], flag=1)],
        }
    ).encode()
    assert (
        C._compare_bytes(c_bool, c_int, "report.json", "/ref", "/got", None, None)
        is not None
    )


def test_aud002_compare_image_rejects_added_coherent_silkscreen_features():
    """AUD-002 (Probe #17/#12): `compare_image` must reject coherent added high-contrast
    features (36 silkscreen boxes and a 720x320 2px outline) symmetrically in both
    directions while still accepting benign 1-px edge AA / gentle noise variations."""
    from PIL import Image, ImageDraw

    def _board(silk: bool, *, pad_shift: int = 0) -> bytes:
        im = Image.new("RGB", (1280, 960), "white")
        d = ImageDraw.Draw(im)
        d.rounded_rectangle((150, 150, 1130, 810), 25, "#154a31")
        for i in range(36):
            x = 200 + 50 * (i % 18) + pad_shift
            y = (200, 760)[i // 18]
            d.ellipse((x - 12, y - 12, x + 12, y + 12), "gold")
            d.ellipse((x - 6, y - 6, x + 6, y + 6), "black")
            if silk:
                d.rectangle((x - 20, y - 20, x + 20, y + 20), outline="white")
        buf = io.BytesIO()
        im.save(buf, "PNG")
        return buf.getvalue()

    no_silk = _board(False)
    with_silk = _board(True)
    # Added 36 white silkscreen boxes MUST FAIL in both directions.
    err_add = M.compare_image(no_silk, with_silk)
    err_del = M.compare_image(with_silk, no_silk)
    assert err_add is not None and "extra coherent features" in err_add
    assert err_del is not None and "missing coherent features" in err_del

    # Benign 1-px edge shift on pads MUST STILL PASS.
    assert M.compare_image(no_silk, _board(False, pad_shift=1)) is None

    # Probe #12: 720x320 2px-wide added white outline MUST FAIL in both directions.
    im0 = Image.new("RGB", (1280, 960), "white")
    d0 = ImageDraw.Draw(im0)
    d0.rounded_rectangle((150, 150, 1130, 810), 25, "#154a31")
    im1 = im0.copy()
    d1 = ImageDraw.Draw(im1)
    d1.rectangle((280, 320, 1000, 640), outline="white", width=2)
    b0, b1 = io.BytesIO(), io.BytesIO()
    im0.save(b0, "PNG")
    im1.save(b1, "PNG")
    assert M.compare_image(b0.getvalue(), b1.getvalue()) is not None
    assert M.compare_image(b1.getvalue(), b0.getvalue()) is not None


def test_aud003_board_path_uuid_sheet_membership_preserved():
    """AUD-003 (Probe #18): Standalone board UUID masking must preserve which footprints
    share hierarchical sheet prefixes (rejecting equal-size sheet redistribution) while
    accepting valid fresh UUID bijections, item permutations, and trusted shared_ids."""
    import uuid as _uuid

    def _board(
        *, swap: bool = False, seed_offset: int = 0, reverse_order: bool = False
    ) -> bytes:
        def uid(i: int) -> str:
            return str(
                _uuid.UUID(int=0x12341234123441118283929101010101 + seed_offset + i)
            )

        hdr = ["(kicad_pcb", " (version 20260206)", ' (generator "pcbnew")']
        fps = []
        for i in range(48):
            sheet = i // 12 if not swap else i % 4
            fps.append(
                f' (footprint "Resistor_SMD:R_0603_1608Metric" (layer "F.Cu") '
                f'(uuid "{uid(i)}") (at {10 + i % 12 * 5} {10 + i // 12 * 10}) '
                f'(property "Reference" "R{i + 1}") '
                f'(path "/{uid(60 + sheet)}/{uid(100 + i)}"))'
            )
        if reverse_order:
            fps.reverse()
        return ("\n".join(hdr + fps) + "\n)\n").encode()

    ref_b = _board(swap=False)
    swapped_b = _board(swap=True)
    # Redistributing 48 footprints across 4 equal-size sheets MUST FAIL.
    assert (
        C._compare_bytes(ref_b, swapped_b, "out.kicad_pcb", "/ref", "/got", None, None)
        is not None
    )

    # Valid fresh UUID bijection + reversed footprint order MUST PASS.
    renamed_reordered = _board(swap=False, seed_offset=777777, reverse_order=True)
    assert (
        C._compare_bytes(
            ref_b, renamed_reordered, "out.kicad_pcb", "/ref", "/got", None, None
        )
        is None
    )

    # Literal `<PATH_ID:...>` spoofing MUST FAIL.
    spoof = ref_b.replace(
        b"12341234-1234-4111-8283-92910101013d", b"<PATH_ID:deadbeef1234>"
    )
    assert (
        C._compare_bytes(ref_b, spoof, "out.kicad_pcb", "/ref", "/got", None, None)
        is not None
    )


def test_aud005_compare_image_rejects_omitted_or_added_low_contrast_traces():
    """AUD-005 (Probes #11/#12/#13): `compare_image` must reject omitted or added layers of
    moderate-contrast copper traces under solder mask (`#28662c` over `#12432c`) cleanly,
    with Lanczos antialiasing, and with independent seeded ±4-level noise in both
    directions, while accepting BOX vs LANCZOS AA, independent ±4..±8 noise, and mild
    lighting shifts on identical artwork."""
    from PIL import Image, ImageDraw

    def _to_png(im: Image.Image) -> bytes:
        buf = io.BytesIO()
        im.save(buf, "PNG")
        return buf.getvalue()

    def _board(traces: bool, *, scale: int = 1, filt=Image.Resampling.LANCZOS):
        w, h = 960 * scale, 640 * scale
        im = Image.new("RGB", (w, h), "white")
        d = ImageDraw.Draw(im)
        d.rectangle((55 * scale, 55 * scale, 905 * scale, 585 * scale), "#12432c")
        for x in range(135, 855, 30):
            if traces:
                d.line(
                    (
                        (x * scale, 100 * scale),
                        (x * scale, 240 * scale),
                        ((x + 50) * scale, 290 * scale),
                        ((x + 50) * scale, 540 * scale),
                    ),
                    "#28662c",
                    4 * scale,
                )
            for u, v in ((x, 100), (x + 50, 540)):
                d.ellipse(
                    (
                        (u - 11) * scale,
                        (v - 11) * scale,
                        (u + 11) * scale,
                        (v + 11) * scale,
                    ),
                    "gold",
                )
        if scale > 1:
            im = im.resize((960, 640), filt)
        return im

    # 1. Probe #13: clean traces omitted or added MUST FAIL in both directions.
    p1 = _to_png(_board(True, scale=1))
    p0 = _to_png(_board(False, scale=1))
    e_miss = M.compare_image(p1, p0)
    e_extra = M.compare_image(p0, p1)
    assert e_miss is not None and "missing coherent moderate-contrast" in e_miss
    assert e_extra is not None and "extra coherent moderate-contrast" in e_extra

    # 2. Probe #11: Lanczos AA traces omitted or added MUST FAIL in both directions;
    #    BOX vs LANCZOS AA of the identical board MUST PASS in both directions.
    aa1 = _board(True, scale=2, filt=Image.Resampling.LANCZOS)
    aa0 = _board(False, scale=2, filt=Image.Resampling.LANCZOS)
    box1 = _board(True, scale=2, filt=Image.Resampling.BOX)
    pa1, pa0, pbox1 = _to_png(aa1), _to_png(aa0), _to_png(box1)
    assert M.compare_image(pa1, pa0) is not None
    assert M.compare_image(pa0, pa1) is not None
    assert M.compare_image(pbox1, pa1) is None
    assert M.compare_image(pa1, pbox1) is None

    # 3. Probe #12: independent seeded +-4-level noise with traces omitted/added MUST FAIL;
    #    independent +-4 / +-8 noise + mild lighting on identical artwork MUST PASS.
    rng1 = np.random.default_rng(11)
    rng2 = np.random.default_rng(22)
    arr1 = np.clip(
        np.asarray(aa1, np.int16) + rng1.integers(-4, 5, size=(640, 960, 3)), 0, 255
    ).astype(np.uint8)
    arr0 = np.clip(
        np.asarray(aa0, np.int16) + rng2.integers(-4, 5, size=(640, 960, 3)), 0, 255
    ).astype(np.uint8)
    pn1 = _to_png(Image.fromarray(arr1))
    pn0 = _to_png(Image.fromarray(arr0))
    assert M.compare_image(pn1, pn0) is not None
    assert M.compare_image(pn0, pn1) is not None

    arr1_other = np.clip(
        np.asarray(aa1, np.int16) + rng2.integers(-4, 5, size=(640, 960, 3)), 0, 255
    ).astype(np.uint8)
    assert M.compare_image(pn1, _to_png(Image.fromarray(arr1_other))) is None

    arr1_lit = np.clip(
        np.asarray(aa1, np.int16) + 5 + rng2.integers(-8, 9, size=(640, 960, 3)), 0, 255
    ).astype(np.uint8)
    assert M.compare_image(pa1, _to_png(Image.fromarray(arr1_lit))) is None


def test_aud005_thin_480x270_traces_rejected():
    """AUD-005 (480x270 thin traces): 1.0, 1.25, 1.5, 2.0, 3.0, and 4.0 px moderate-contrast
    copper traces (`#28662c` over `#12432c`) omitted or added at 480x270 (clean and 4x
    supersampled + Lanczos + independent seeded ±4 noise) MUST FAIL in both directions, while
    ±4/±8 noise, mild lighting, BOX vs LANCZOS AA, and 1-px trace shift MUST PASS."""
    from PIL import Image, ImageDraw

    def _to_png(im: Image.Image) -> bytes:
        buf = io.BytesIO()
        im.save(buf, "PNG")
        return buf.getvalue()

    def _board_480(
        traces: bool,
        *,
        width_px: float = 1.0,
        scale: int = 4,
        filt=Image.Resampling.LANCZOS,
        x_shift: int = 0,
    ) -> Image.Image:
        w, h = 480 * scale, 270 * scale
        im = Image.new("RGB", (w, h), "white")
        d = ImageDraw.Draw(im)
        d.rectangle((28 * scale, 28 * scale, 452 * scale, 242 * scale), "#12432c")
        lw = max(1, round(width_px * scale))
        for i in range(36):
            x = 55 + i * 10
            if traces:
                tx = x + x_shift
                d.line(
                    (
                        (tx * scale, 45 * scale),
                        (tx * scale, 110 * scale),
                        ((tx + 15) * scale, 130 * scale),
                        ((tx + 15) * scale, 225 * scale),
                    ),
                    "#28662c",
                    lw,
                )
            for u, v in ((x, 45), (x + 15, 225)):
                d.ellipse(
                    (
                        (u - 4) * scale,
                        (v - 4) * scale,
                        (u + 4) * scale,
                        (v + 4) * scale,
                    ),
                    "gold",
                )
        if scale > 1:
            im = im.resize((480, 270), filt)
        return im

    # 1. Clean 1px traces at 480x270 -> MUST FAIL both directions.
    clean1 = _to_png(_board_480(True, width_px=1.0, scale=1))
    clean0 = _to_png(_board_480(False, width_px=1.0, scale=1))
    assert M.compare_image(clean1, clean0) is not None
    assert M.compare_image(clean0, clean1) is not None

    # 2. 4x supersampled + Lanczos + independent seeded ±4 noise at 1.0..4.0 px -> MUST FAIL both ways.
    rng0 = np.random.default_rng(22)
    base0 = np.asarray(_board_480(False, width_px=1.0, scale=4), np.int16)
    noisy0 = _to_png(
        Image.fromarray(
            np.clip(base0 + rng0.integers(-4, 5, size=base0.shape), 0, 255).astype(
                np.uint8
            )
        )
    )
    for wpx in (1.0, 1.25, 1.5, 2.0, 3.0, 4.0):
        rng1 = np.random.default_rng(11)
        im1 = _board_480(True, width_px=wpx, scale=4)
        arr1 = np.asarray(im1, np.int16)
        noisy1 = _to_png(
            Image.fromarray(
                np.clip(arr1 + rng1.integers(-4, 5, size=arr1.shape), 0, 255).astype(
                    np.uint8
                )
            )
        )
        assert M.compare_image(noisy1, noisy0) is not None
        assert M.compare_image(noisy0, noisy1) is not None

    # 3. Positive controls on 480x270 1.0px traces: ±4 noise, ±8 noise + 5 lighting,
    #    BOX vs LANCZOS AA, and 1-px trace shift MUST ALL PASS.
    im_ref = _board_480(True, width_px=1.0, scale=4, filt=Image.Resampling.LANCZOS)
    im_box = _board_480(True, width_px=1.0, scale=4, filt=Image.Resampling.BOX)
    im_shift1 = _board_480(
        True, width_px=1.0, scale=4, filt=Image.Resampling.LANCZOS, x_shift=1
    )
    ref_png = _to_png(im_ref)
    assert M.compare_image(ref_png, _to_png(im_box)) is None
    assert M.compare_image(ref_png, _to_png(im_shift1)) is None

    arr_ref = np.asarray(im_ref, np.int16)
    n4_a = _to_png(
        Image.fromarray(
            np.clip(
                arr_ref + np.random.default_rng(11).integers(-4, 5, size=arr_ref.shape),
                0,
                255,
            ).astype(np.uint8)
        )
    )
    n4_b = _to_png(
        Image.fromarray(
            np.clip(
                arr_ref + np.random.default_rng(22).integers(-4, 5, size=arr_ref.shape),
                0,
                255,
            ).astype(np.uint8)
        )
    )
    assert M.compare_image(n4_a, n4_b) is None

    n8_lit = _to_png(
        Image.fromarray(
            np.clip(
                arr_ref
                + 5
                + np.random.default_rng(33).integers(-8, 9, size=arr_ref.shape),
                0,
                255,
            ).astype(np.uint8)
        )
    )
    assert M.compare_image(ref_png, n8_lit) is None


def test_aud005_short_252_traces_and_pm8_noisy_1px_traces_rejected():
    """AUD-005 (Probes #22, #7, #11): Omitting or adding 252 short pad-to-pad traces
    (widths 1.0..2.0 px at 480x270, 4x Lanczos) or long 1px traces under independent ±8
    ray-tracer noise MUST FAIL in both directions, while identical boards with independent
    ±8 noise (+ mild lighting) MUST PASS."""
    from PIL import Image, ImageDraw

    def _to_png(im: Image.Image) -> bytes:
        buf = io.BytesIO()
        im.save(buf, "PNG")
        return buf.getvalue()

    # 1. Probe #22/#7: 252 short pad-to-pad traces at 480x270 across widths 1.0..2.0 px
    for wpx in (1.0, 1.25, 1.5, 2.0):
        lw = max(1, round(wpx * 4))
        imgs = []
        for has_traces in (False, True):
            im = Image.new("RGB", (1920, 1080), "white")
            d = ImageDraw.Draw(im)
            d.rectangle((100, 100, 1820, 980), "#12432c")
            for x in range(200, 1640, 40):
                for y in range(180, 880, 100):
                    if has_traces:
                        d.line(
                            ((x, y), (x, y + 30), (x + 20, y + 50), (x + 20, y + 80)),
                            "#28662c",
                            lw,
                        )
                    for u, v in ((x, y), (x + 20, y + 80)):
                        d.ellipse((u - 9, v - 9, u + 9, v + 9), "gold")
            imgs.append(_to_png(im.resize((480, 270), Image.Resampling.LANCZOS)))
        assert M.compare_image(imgs[1], imgs[0]) is not None
        assert M.compare_image(imgs[0], imgs[1]) is not None

    # 2. Probe #11: long 1px traces at 480x270 under independent ±8 noise
    def _long_1px(traces: bool) -> np.ndarray:
        im = Image.new("RGB", (1920, 1080), "white")
        d = ImageDraw.Draw(im)
        d.rectangle((112, 112, 1808, 968), "#12432c")
        for i in range(36):
            x = (55 + i * 10) * 4
            if traces:
                d.line(((x, 180), (x, 440), (x + 60, 520), (x + 60, 900)), "#28662c", 4)
            for u, v in ((x, 180), (x + 60, 900)):
                d.ellipse((u - 16, v - 16, u + 16, v + 16), "gold")
        return np.asarray(im.resize((480, 270), Image.Resampling.LANCZOS), np.int16)

    a1, a0 = _long_1px(True), _long_1px(False)
    r1, r2 = np.random.default_rng(11), np.random.default_rng(22)
    n1 = _to_png(
        Image.fromarray(
            np.clip(a1 + r1.integers(-8, 9, size=a1.shape), 0, 255).astype(np.uint8)
        )
    )
    n0 = _to_png(
        Image.fromarray(
            np.clip(a0 + r2.integers(-8, 9, size=a0.shape), 0, 255).astype(np.uint8)
        )
    )
    assert M.compare_image(n1, n0) is not None
    assert M.compare_image(n0, n1) is not None

    # Same board with independent ±8 noise (and ±8 + 5 lighting) MUST PASS.
    n1_other = _to_png(
        Image.fromarray(
            np.clip(a1 + r2.integers(-8, 9, size=a1.shape), 0, 255).astype(np.uint8)
        )
    )
    assert M.compare_image(n1, n1_other) is None
    n1_lit = _to_png(
        Image.fromarray(
            np.clip(a1 + 5 + r2.integers(-8, 9, size=a1.shape), 0, 255).astype(np.uint8)
        )
    )
    assert (
        M.compare_image(_to_png(Image.fromarray(a1.astype(np.uint8))), n1_lit) is None
    )


def test_aud006_ipc2581_history_record_timestamps_normalised(tmp_path: Path):
    """AUD-006 (Probes #20, #21, #8): IPC-2581 `<HistoryRecord>` `origination` and
    `lastChange` valid ISO date/datetime attributes must normalise cleanly in plain,
    namespaced, multi-line, and archived XML while keeping software, revision, board data,
    and invalid non-date values strictly compared."""
    s20 = (
        '<IPC-2581 revision="C">\n'
        '<HistoryRecord number="1" origination="2025-03-12T12:25:42" '
        'software="KiCad" lastChange="2025-03-12T12:25:42">\n'
        "</HistoryRecord>\n"
        "</IPC-2581>\n"
    )
    # Timestamp & timezone/fractional variants -> MUST PASS.
    assert (
        C._compare_bytes(
            s20.encode(),
            s20.replace("12:25:42", "12:27:03").encode(),
            "out/board.xml",
            "/ref",
            "/got",
            None,
            None,
        )
        is None
    )
    assert (
        C._compare_bytes(
            s20.encode(),
            s20.replace("2025-03-12T12:25:42", "2026-07-04T08:15:00.250Z").encode(),
            "out/board.xml",
            "/ref",
            "/got",
            None,
            None,
        )
        is None
    )

    # Probe #8: date-only values -> MUST PASS.
    s8 = s20.replace("2025-03-12T12:25:42", "2025-03-12")
    assert (
        C._compare_bytes(
            s8.encode(),
            s8.replace("2025-03-12", "2026-01-20").encode(),
            "out/board.xml",
            "/ref",
            "/got",
            None,
            None,
        )
        is None
    )

    # Probe #21: namespaced multi-line HistoryRecord + FileRevision/SoftwarePackage
    s21 = (
        '<ipc:IPC-2581 xmlns:ipc="http://webstds.ipc.org/2581" revision="C">\n'
        '  <ipc:HistoryRecord number="1"\n'
        '    origination="2025-03-12T12:25:42+00:00"\n'
        '    software="KiCad"\n'
        '    lastChange="2025-03-12T12:25:42+00:00">\n'
        '    <ipc:FileRevision fileRevisionId="1" comment="init">\n'
        '      <ipc:SoftwarePackage name="KiCad" revision="10.0.8" vendor="KiCad"/>\n'
        "    </ipc:FileRevision>\n"
        "  </ipc:HistoryRecord>\n"
        "</ipc:IPC-2581>\n"
    )
    assert (
        C._compare_bytes(
            s21.encode(),
            s21.replace("12:25:42+00:00", "14:00:00Z").encode(),
            "out/board.xml",
            "/ref",
            "/got",
            None,
            None,
        )
        is None
    )

    # Negative controls: altered revision, software, SoftwarePackage, or non-date origination MUST FAIL.
    for mutated in (
        s21.replace("10.0.8", "9.0.0"),
        s21.replace('revision="C"', 'revision="B"'),
        s21.replace('software="KiCad"', 'software="Other"'),
        s21.replace("2025-03-12T12:25:42+00:00", "invalid"),
    ):
        assert (
            C._compare_bytes(
                s21.encode(),
                mutated.encode(),
                "out/board.xml",
                "/ref",
                "/got",
                None,
                None,
            )
            is not None
        )

    # Archived IPC-2581 XML inside .zip -> timestamp diff passes, software revision diff fails.
    def _mk_zip(xml_str: str) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("board.xml", xml_str)
        return buf.getvalue()

    z_ref = _mk_zip(s21)
    z_ok = tmp_path / "ok.zip"
    z_bad = tmp_path / "bad.zip"
    z_ok.write_bytes(_mk_zip(s21.replace("12:25:42+00:00", "19:59:59Z")))
    z_bad.write_bytes(_mk_zip(s21.replace("10.0.8", "9.0.0")))
    assert C.compare_file(z_ref, str(z_ok), "out/board.zip", "/ref", "/got") is None
    assert (
        C.compare_file(z_ref, str(z_bad), "out/board.zip", "/ref", "/got") is not None
    )


def test_aud005_dense_pad_pitch_and_subpixel_noisy_1px_traces_rejected():
    """AUD-005 (Probes #9, #14, #7): Dense short pad-to-pad connections at 9-14 px pitch
    (2px and 3px wide, 480x270, 4x Lanczos) and 36 long 1px traces under independent ±8
    noise across all 4 subpixel alignments (0, 0.25, 0.5, 0.75 px) MUST FAIL in both
    directions, while BOX vs LANCZOS AA, ±8 noise, and 1-px trace shifts MUST PASS."""
    from PIL import Image, ImageDraw

    def _to_png(im: Image.Image) -> bytes:
        buf = io.BytesIO()
        im.save(buf, "PNG")
        return buf.getvalue()

    # 1. Probes #9 & #14: dense pad arrays at 9-14 px pitch with 2px & 3px connections
    for pitch, lw in ((9, 8), (11, 8), (11, 12), (14, 8)):
        step = pitch * 4
        imgs = []
        for has_traces in (False, True):
            im = Image.new("RGB", (1920, 1080), "white")
            d = ImageDraw.Draw(im)
            d.rectangle((100, 100, 1820, 980), "#12432c")
            for x in range(160, 1760, step):
                for y in range(160, 920, step * 2):
                    if has_traces:
                        d.line(((x, y), (x, y + step)), "#28662c", lw)
                    for v in (y, y + step):
                        d.ellipse((x - 9, v - 9, x + 9, v + 9), "gold")
            imgs.append(im.resize((480, 270), Image.Resampling.LANCZOS))
        p0, p1 = _to_png(imgs[0]), _to_png(imgs[1])
        assert M.compare_image(p1, p0) is not None
        assert M.compare_image(p0, p1) is not None
        if (pitch, lw) == (11, 8):
            # BOX vs LANCZOS AA on the same dense 333-pad board MUST PASS.
            im_full = Image.new("RGB", (1920, 1080), "white")
            df = ImageDraw.Draw(im_full)
            df.rectangle((100, 100, 1820, 980), "#12432c")
            for x in range(160, 1760, step):
                for y in range(160, 920, step * 2):
                    df.line(((x, y), (x, y + step)), "#28662c", lw)
                    for v in (y, y + step):
                        df.ellipse((x - 9, v - 9, x + 9, v + 9), "gold")
            p_box = _to_png(im_full.resize((480, 270), Image.Resampling.BOX))
            assert M.compare_image(p1, p_box) is None

    # 2. Probe #7: 36 long 1px traces under independent ±8 noise across all 4 subpixel phases
    for dx_sub in (0, 1, 2, 3):
        arrs = []
        for has_traces in (False, True):
            im = Image.new("RGB", (1920, 1080), "white")
            d = ImageDraw.Draw(im)
            d.rectangle((112, 112, 1808, 968), "#12432c")
            for i in range(36):
                x = (55 + i * 10) * 4 + dx_sub
                if has_traces:
                    d.line(
                        ((x, 180), (x, 440), (x + 60, 520), (x + 60, 900)),
                        "#28662c",
                        4,
                    )
                for u, v in ((x, 180), (x + 60, 900)):
                    d.ellipse((u - 16, v - 16, u + 16, v + 16), "gold")
            arrs.append(
                np.asarray(im.resize((480, 270), Image.Resampling.LANCZOS), np.int16)
            )
        r1, r2 = np.random.default_rng(11), np.random.default_rng(22)
        n1 = _to_png(
            Image.fromarray(
                np.clip(
                    arrs[1] + r1.integers(-8, 9, size=arrs[1].shape), 0, 255
                ).astype(np.uint8)
            )
        )
        n0 = _to_png(
            Image.fromarray(
                np.clip(
                    arrs[0] + r2.integers(-8, 9, size=arrs[0].shape), 0, 255
                ).astype(np.uint8)
            )
        )
        assert M.compare_image(n1, n0) is not None
        assert M.compare_image(n0, n1) is not None
        # Identical artwork with independent ±8 noise MUST PASS.
        n1_b = _to_png(
            Image.fromarray(
                np.clip(
                    arrs[1] + r2.integers(-8, 9, size=arrs[1].shape), 0, 255
                ).astype(np.uint8)
            )
        )
        assert M.compare_image(n1, n1_b) is None


def test_aud005_signed_residual_probe4_probe18_probe19_and_controls():
    """AUD-005 (Probes #4, #18, #19): Repeated short 2-3 px pad-to-pad connections at
    9-11 px pitch (including varied per-row/column subpixel phases, annular pads with dark
    drill holes, and half-board swap) MUST FAIL in both directions via signed one-sided
    smoothed residual accumulation, while BOX/BILINEAR vs LANCZOS AA, ±8 noise + lighting
    offsets, and smooth board lighting gradients MUST PASS."""
    from PIL import Image, ImageDraw

    def _to_png(im: Image.Image) -> bytes:
        buf = io.BytesIO()
        im.save(buf, "PNG")
        return buf.getvalue()

    def _add_noise(
        im: Image.Image, amp: int, seed: int, offset: int = 0
    ) -> Image.Image:
        rng = np.random.default_rng(seed)
        arr = (
            np.asarray(im, dtype=np.int16)
            + offset
            + rng.integers(-amp, amp + 1, size=np.asarray(im).shape, dtype=np.int16)
        )
        return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), im.mode)

    def _make_probe4(
        with_traces: bool,
        resample: Image.Resampling = Image.Resampling.LANCZOS,
        half_swap: bool = False,
    ) -> Image.Image:
        a = Image.new("RGB", (1920, 1080), "white")
        d = ImageDraw.Draw(a)
        d.rectangle((100, 100, 1820, 980), "#12432c")
        for x in range(162, 1760, 44):
            for y in range(160, 920, 72):
                draw_t = (
                    with_traces
                    if not half_swap
                    else (x < 960 if with_traces else x >= 960)
                )
                if draw_t:
                    d.line(((x, y), (x, y + 36)), "#28662c", 12)
                for v in (y, y + 36):
                    d.ellipse((x - 9, v - 9, x + 9, v + 9), "gold")
        return a.resize((480, 270), resample)

    def _make_probe18(with_traces: bool) -> Image.Image:
        a = Image.new("RGB", (1920, 1080), "white")
        d = ImageDraw.Draw(a)
        d.rectangle((100, 100, 1820, 980), "#12432c")
        for ci, x0 in enumerate(range(162, 1760, 44)):
            for ri, y0 in enumerate(range(160, 920, 72)):
                x = x0 + (ci % 4)
                y = y0 + (ri % 4)
                if with_traces:
                    d.line(((x, y), (x, y + 36)), "#28662c", 10)
                for v in (y, y + 36):
                    d.ellipse((x - 9, v - 9, x + 9, v + 9), "gold")
        return a.resize((480, 270), Image.Resampling.LANCZOS)

    def _make_probe19(
        with_traces: bool, resample: Image.Resampling = Image.Resampling.LANCZOS
    ) -> Image.Image:
        a = Image.new("RGB", (1920, 1080), "white")
        d = ImageDraw.Draw(a)
        d.rectangle((100, 100, 1820, 980), "#12432c")
        for x in range(162, 1760, 44):
            for y in range(160, 920, 88):
                if with_traces:
                    d.line(((x, y), (x, y + 44)), "#28662c", 8)
                for v in (y, y + 44):
                    d.ellipse((x - 10, v - 10, x + 10, v + 10), "gold")
                    d.ellipse((x - 4, v - 4, x + 4, v + 4), "#101010")
        return a.resize((480, 270), resample)

    # Probe #4 (407 3px connections at 9px pitch), with/without noise+lighting, and half-swap
    p4_1, p4_0 = _make_probe4(True), _make_probe4(False)
    for a_im, b_im in (
        (p4_1, p4_0),
        (_add_noise(p4_1, 8, 1), _add_noise(p4_0, 8, 2, 5)),
        (_make_probe4(True, half_swap=True), _make_probe4(False, half_swap=True)),
        (_make_probe18(True), _make_probe18(False)),
        (_make_probe19(True), _make_probe19(False)),
    ):
        pa, pb = _to_png(a_im), _to_png(b_im)
        assert M.compare_image(pa, pb) is not None
        assert M.compare_image(pb, pa) is not None

    # Positive controls MUST PASS in both directions: BOX/BILINEAR vs LANCZOS,
    # independent ±8 noise + lighting offset, and foreground-only lighting/gradient.
    p19_1 = _make_probe19(True)
    small_b = np.full((270, 480, 3), (235, 238, 242), dtype=np.uint8)
    small_b[60:210, 90:390] = (20, 87, 58)
    rng = np.random.default_rng(7)
    small_lit = small_b.copy().astype(np.int16)
    small_lit[60:210, 90:390] += 10 + rng.integers(
        -6, 7, size=(150, 300, 3), dtype=np.int16
    )
    grad_b = small_b.copy().astype(np.float32)
    grad_b[60:210, 90:390] += np.linspace(-8, 8, 300)[None, :, None] + rng.integers(
        -6, 7, size=(150, 300, 3)
    )
    for a_im, b_im in (
        (_make_probe4(True, Image.Resampling.BOX), p4_1),
        (_make_probe4(True, Image.Resampling.BILINEAR), p4_1),
        (_make_probe19(True, Image.Resampling.BOX), p19_1),
        (_make_probe19(True, Image.Resampling.BILINEAR), p19_1),
        (_add_noise(p4_1, 8, 1), _add_noise(p4_1, 8, 2)),
        (p4_1, _add_noise(p4_1, 8, 2, 8)),
        (
            Image.fromarray(small_b),
            Image.fromarray(np.clip(small_lit, 0, 255).astype(np.uint8)),
        ),
        (
            Image.fromarray(small_b),
            Image.fromarray(np.clip(np.round(grad_b), 0, 255).astype(np.uint8)),
        ),
    ):
        pa, pb = _to_png(a_im), _to_png(b_im)
        assert M.compare_image(pa, pb) is None
        assert M.compare_image(pb, pa) is None


def test_aud005_interleaved_swapped_and_1px_11px_pitch_traces_rejected():
    """AUD-005 (Probes #14, #6, #12): Alternating swapped pad-to-pad connections (407
    traces moved from even to odd pad pairs), switched rows, and 333 1px traces at 11px
    pitch (with and without independent ±8 noise) MUST FAIL in both directions, while
    BOX/BILINEAR vs LANCZOS AA and ±8 noise+lighting controls on the same layouts PASS."""
    from PIL import Image, ImageDraw

    def _to_png(im: Image.Image) -> bytes:
        buf = io.BytesIO()
        im.save(buf, "PNG")
        return buf.getvalue()

    def _add_noise(im: Image.Image, amp: int, seed: int) -> Image.Image:
        rng = np.random.default_rng(seed)
        arr = np.asarray(im, dtype=np.int16) + rng.integers(
            -amp, amp + 1, size=np.asarray(im).shape, dtype=np.int16
        )
        return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), im.mode)

    def _make_probe14(
        parity: int, resample: Image.Resampling = Image.Resampling.LANCZOS
    ) -> Image.Image:
        a = Image.new("RGB", (1920, 1080), "white")
        d = ImageDraw.Draw(a)
        d.rectangle((100, 100, 1820, 980), "#12432c")
        for ci, x in enumerate(range(162, 1760, 44)):
            for ri, y in enumerate(range(160, 920, 72)):
                if (ci + ri) % 2 == parity:
                    d.line(((x, y), (x, y + 36)), "#28662c", 12)
                for v in (y, y + 36):
                    d.ellipse((x - 9, v - 9, x + 9, v + 9), "gold")
        return a.resize((480, 270), resample)

    def _make_probe6(row_parity: int) -> Image.Image:
        a = Image.new("RGB", (1920, 1080), "white")
        d = ImageDraw.Draw(a)
        d.rectangle((100, 100, 1820, 980), "#12432c")
        for x in range(162, 1760, 44):
            for ri, y in enumerate(range(160, 920, 72)):
                if ri % 2 == row_parity:
                    d.line(((x, y), (x, y + 36)), "#28662c", 12)
                for v in (y, y + 36):
                    d.ellipse((x - 9, v - 9, x + 9, v + 9), "gold")
        return a.resize((480, 270), Image.Resampling.LANCZOS)

    def _make_probe12(
        with_traces: bool, resample: Image.Resampling = Image.Resampling.LANCZOS
    ) -> Image.Image:
        a = Image.new("RGB", (1920, 1080), "white")
        d = ImageDraw.Draw(a)
        d.rectangle((100, 100, 1820, 980), "#12432c")
        for x in range(162, 1760, 44):
            for y in range(160, 920, 88):
                if with_traces:
                    d.line(((x, y), (x, y + 44)), "#28662c", 4)
                for v in (y, y + 44):
                    d.ellipse((x - 9, v - 9, x + 9, v + 9), "gold")
        return a.resize((480, 270), resample)

    p14_0, p14_1 = _make_probe14(0), _make_probe14(1)
    p6_0, p6_1 = _make_probe6(0), _make_probe6(1)
    p12_1, p12_0 = _make_probe12(True), _make_probe12(False)

    for a_im, b_im in (
        (p14_0, p14_1),
        (_add_noise(p14_0, 8, 1), _add_noise(p14_1, 8, 2)),
        (p6_0, p6_1),
        (p12_1, p12_0),
        (_add_noise(p12_1, 8, 1), _add_noise(p12_0, 8, 2)),
    ):
        pa, pb = _to_png(a_im), _to_png(b_im)
        assert M.compare_image(pa, pb) is not None
        assert M.compare_image(pb, pa) is not None

    # Positive controls on the same dense layouts MUST PASS in both directions.
    for a_im, b_im in (
        (_make_probe14(0, Image.Resampling.BOX), p14_0),
        (_make_probe14(0, Image.Resampling.BILINEAR), p14_0),
        (_make_probe12(True, Image.Resampling.BOX), p12_1),
        (_add_noise(p14_0, 8, 1), _add_noise(p14_0, 8, 2)),
        (_add_noise(p12_1, 8, 1), _add_noise(p12_1, 8, 2)),
    ):
        pa, pb = _to_png(a_im), _to_png(b_im)
        assert M.compare_image(pa, pb) is None
        assert M.compare_image(pb, pa) is None


def test_aud009_populated_pcb_multifilter_aa_and_aud005_probe12_swapped_2px_traces():
    """AUD-009 (Probes #16 & #10) + AUD-005 (Probe #12):
    - Identical populated PCB renders (105 silkscreen labels, outlines, gold pads on green
      solder mask at 0°, 7°, and 25°) MUST PASS across all pairs of LANCZOS, BILINEAR,
      BICUBIC, and BOX downsampling filters, while deleting the labels MUST FAIL.
    - Moving 407 2px moderate-contrast #245f2c traces between alternating 9px-pitch pad
      gaps MUST FAIL in both directions (and with independent ±8 noise)."""
    from PIL import Image, ImageDraw, ImageFont

    def _to_png(im: Image.Image) -> bytes:
        buf = io.BytesIO()
        im.save(buf, "PNG")
        return buf.getvalue()

    # 1. AUD-009: Probe #16 & Probe #10 (0°, 7°, 25°) across all 4 downsampling filters
    base = Image.new("RGB", (1920, 1080), "#dedede")
    d = ImageDraw.Draw(base)
    d.rounded_rectangle((160, 180, 1760, 900), 40, "#12432c")
    font = ImageFont.load_default(24)
    for i, x in enumerate(range(210, 1700, 100)):
        for j, y in enumerate(range(210, 840, 90)):
            d.text((x, y), f"R{i * 7 + j}", font=font, fill="#efefef")
            d.rectangle((x, y + 30, x + 70, y + 64), outline="#efefef", width=4)
            for u in (x + 5, x + 46):
                d.rectangle((u, y + 34, u + 19, y + 60), "#debe31")

    for angle in (0, 7, 25):
        src = (
            base.rotate(angle, resample=Image.Resampling.BICUBIC, fillcolor="#dedede")
            if angle
            else base
        )
        rendered = {
            f: _to_png(src.resize((480, 270), Image.Resampling(f)))
            for f in (1, 2, 3, 4)
        }
        for i in (1, 2, 3, 4):
            for j in range(i + 1, 5):
                assert M.compare_image(rendered[i], rendered[j]) is None, (
                    f"ang={angle} f={i} vs {j}"
                )
                assert M.compare_image(rendered[j], rendered[i]) is None, (
                    f"ang={angle} f={j} vs {i}"
                )
        if angle == 0:
            # Negative control: deleting the 105 labels MUST FAIL both ways.
            no_lbl = Image.new("RGB", (1920, 1080), "#dedede")
            dn = ImageDraw.Draw(no_lbl)
            dn.rounded_rectangle((160, 180, 1760, 900), 40, "#12432c")
            for x in range(210, 1700, 100):
                for y in range(210, 840, 90):
                    dn.rectangle(
                        (x, y + 30, x + 70, y + 64), outline="#efefef", width=4
                    )
                    for u in (x + 5, x + 46):
                        dn.rectangle((u, y + 34, u + 19, y + 60), "#debe31")
            p_nolbl = _to_png(no_lbl.resize((480, 270), Image.Resampling.LANCZOS))
            assert M.compare_image(rendered[1], p_nolbl) is not None
            assert M.compare_image(p_nolbl, rendered[1]) is not None

    # 2. AUD-005 Probe #12: 407 2px #245f2c traces swapped between alternating 9px-pitch gaps
    p12_imgs = []
    for n in range(3):
        a = Image.new("RGB", (1920, 1080), "white")
        da = ImageDraw.Draw(a)
        da.rectangle((100, 100, 1820, 980), "#12432c")
        for x in range(162, 1760, 44):
            for j, y in enumerate(range(160, 920, 36)):
                if j % 2 == n and y + 36 < 920:
                    da.line((x, y, x, y + 36), "#245f2c", 8)
                da.ellipse((x - 9, y - 9, x + 9, y + 9), "gold")
        p12_imgs.append(a.resize((480, 270), Image.Resampling.LANCZOS))
    p12_pngs = [_to_png(im) for im in p12_imgs]
    for i, j in ((0, 1), (1, 0), (0, 2), (2, 0)):
        assert M.compare_image(p12_pngs[i], p12_pngs[j]) is not None

    rng1, rng2 = np.random.default_rng(1), np.random.default_rng(2)
    n0 = _to_png(
        Image.fromarray(
            np.clip(
                np.asarray(p12_imgs[0], np.int16)
                + rng1.integers(-8, 9, size=(270, 480, 3)),
                0,
                255,
            ).astype(np.uint8)
        )
    )
    n1 = _to_png(
        Image.fromarray(
            np.clip(
                np.asarray(p12_imgs[1], np.int16)
                + rng2.integers(-8, 9, size=(270, 480, 3)),
                0,
                255,
            ).astype(np.uint8)
        )
    )
    assert M.compare_image(n0, n1) is not None
    assert M.compare_image(n1, n0) is not None


def test_aud005_probe15_1px_traces_deleted_or_moved_rejected():
    """AUD-005 (Probe #15): Deleting or moving 134 1px moderate-contrast (#245f2c over
    #12432c) connections to alternating gaps (vertical, horizontal, diagonal, short 11px
    pitch, and with independent ±8 noise) MUST FAIL in both directions, while BOX/BILINEAR
    vs LANCZOS AA and independent ±8 noise+lighting on the same 1px layout MUST PASS."""
    from PIL import Image, ImageDraw

    def _to_png(im: Image.Image) -> bytes:
        buf = io.BytesIO()
        im.save(buf, "PNG")
        return buf.getvalue()

    def _add_noise(
        im: Image.Image, amp: int, seed: int, offset: int = 0
    ) -> Image.Image:
        rng = np.random.default_rng(seed)
        arr = (
            np.asarray(im, dtype=np.int16)
            + offset
            + rng.integers(-amp, amp + 1, size=np.asarray(im).shape, dtype=np.int16)
        )
        return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), im.mode)

    # 1. Exact Probe #15 (vertical 1px #245f2c traces: 0=even, 1=odd swapped, 2=deleted)
    raw_src = []
    for n in range(3):
        a = Image.new("RGB", (1920, 1080), "#dedede")
        d = ImageDraw.Draw(a)
        d.rounded_rectangle((100, 100, 1820, 980), 40, "#12432c")
        for x in range(162, 1760, 24):
            for j, y in enumerate(range(160, 921, 190)):
                if j % 2 == n and y < 920:
                    d.line((x, y, x, y + 190), "#245f2c", 4)
                d.ellipse((x - 9, y - 9, x + 9, y + 9), "gold")
        raw_src.append(a)
    p15 = [src.resize((480, 270), Image.Resampling.LANCZOS) for src in raw_src]
    p15_pngs = [_to_png(im) for im in p15]
    for i, j in ((0, 1), (1, 0), (0, 2), (2, 0)):
        assert M.compare_image(p15_pngs[i], p15_pngs[j]) is not None
    # With independent ±8 noise
    n0 = _to_png(_add_noise(p15[0], 8, 1))
    n1 = _to_png(_add_noise(p15[1], 8, 2))
    n2 = _to_png(_add_noise(p15[2], 8, 2))
    assert M.compare_image(n0, n1) is not None and M.compare_image(n1, n0) is not None
    assert M.compare_image(n0, n2) is not None and M.compare_image(n2, n0) is not None

    # Positive controls on the exact same 1px Probe #15 artwork MUST PASS both ways.
    p15_box = _to_png(raw_src[0].resize((480, 270), Image.Resampling.BOX))
    p15_bil = _to_png(raw_src[0].resize((480, 270), Image.Resampling.BILINEAR))
    p15_n0b = _to_png(_add_noise(p15[0], 8, 2, 8))
    for alt in (p15_box, p15_bil, p15_n0b):
        assert M.compare_image(p15_pngs[0], alt) is None
        assert M.compare_image(alt, p15_pngs[0]) is None

    # 2. Horizontal and diagonal 1px #245f2c swapped/deleted variants MUST FAIL both ways.
    for orient in ("horiz", "diag"):
        pair = []
        for n in (0, 1):
            a = Image.new("RGB", (1920, 1080), "#dedede")
            d = ImageDraw.Draw(a)
            d.rounded_rectangle((100, 100, 1820, 980), 40, "#12432c")
            if orient == "horiz":
                for y in range(162, 920, 24):
                    for j, x in enumerate(range(160, 1761, 200)):
                        if j % 2 == n and x < 1760:
                            d.line((x, y, x + 200, y), "#245f2c", 4)
                        d.ellipse((x - 9, y - 9, x + 9, y + 9), "gold")
            else:
                for i in range(40):
                    x0 = 160 + i * 36
                    if i % 2 == n:
                        d.line((x0, 160, x0 + 200, 360), "#245f2c", 4)
                        d.line((x0, 560, x0 + 200, 760), "#245f2c", 4)
            pair.append(_to_png(a.resize((480, 270), Image.Resampling.LANCZOS)))
        assert M.compare_image(pair[0], pair[1]) is not None
        assert M.compare_image(pair[1], pair[0]) is not None


def test_aud005_dark_oblique_traces_aud009_mc_noise_and_subpixel_shifts():
    """AUD-005 (Probe #19 dark & 24:48 oblique 1px traces) + AUD-009 (Probes #16/#15/#10
    960x540 binomial(12, 0.5) & ±11 lighting noise) + Blind Codex subpixel shift (0.25px /
    0.50px on 105 outlines and populated 105-component board at 0°, 7°, 25°)."""
    from PIL import Image, ImageDraw, ImageFont

    def _to_png(im: Image.Image) -> bytes:
        buf = io.BytesIO()
        im.save(buf, "PNG")
        return buf.getvalue()

    def _add_noise(im: Image.Image, amp: int, seed: int) -> Image.Image:
        rng = np.random.default_rng(seed)
        arr = np.asarray(im, dtype=np.int16) + rng.integers(
            -amp, amp + 1, size=np.asarray(im).shape, dtype=np.int16
        )
        return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), im.mode)

    # 1. Probe #19: 134 dark 1px #12432c connections on #245f2c (swapped & deleted, +/-8 noise)
    p19 = []
    for n in range(3):
        a = Image.new("RGB", (480, 270), "#dedede")
        d = ImageDraw.Draw(a)
        d.rounded_rectangle((25, 25, 455, 245), 10, "#245f2c")
        for x in range(40, 440, 6):
            for j, y in enumerate(range(40, 233, 48)):
                if j % 2 == n and j < 4:
                    d.line((x, y, x, y + 48), "#12432c")
                d.ellipse((x - 2, y - 2, x + 2, y + 2), "gold")
        p19.append(a)
    p19_pngs = [_to_png(im) for im in p19]
    for i, j in ((0, 1), (1, 0), (0, 2), (2, 0)):
        assert M.compare_image(p19_pngs[i], p19_pngs[j]) is not None
    assert (
        M.compare_image(
            _to_png(_add_noise(p19[0], 8, 1)), _to_png(_add_noise(p19[1], 8, 2))
        )
        is not None
    )

    # 2. 24:48 (2:1) oblique 1px bright & dark traces (swapped & deleted) MUST FAIL both ways.
    for bg, fg in (("#12432c", "#245f2c"), ("#245f2c", "#12432c")):
        ob = []
        for n in range(3):
            a = Image.new("RGB", (480, 270), "#dedede")
            d = ImageDraw.Draw(a)
            d.rounded_rectangle((25, 25, 455, 245), 10, bg)
            for x in range(40, 400, 12):
                for j, y in enumerate(range(40, 220, 48)):
                    if j % 2 == n and j < 3:
                        d.line((x, y, x + 24, y + 48), fg)
                    d.ellipse((x - 2, y - 2, x + 2, y + 2), "gold")
            ob.append(_to_png(a))
        for i, j in ((0, 1), (1, 0), (0, 2), (2, 0)):
            assert M.compare_image(ob[i], ob[j]) is not None

    # 3. AUD-009 Probes #16/#15/#10: 960x540 binomial(12, 0.5) lighting noise & ±11 noise PASS.
    p16_base = Image.new("RGB", (960, 540), "#888888")
    d16 = ImageDraw.Draw(p16_base)
    d16.rounded_rectangle((25, 25, 935, 515), 10, "#245f2c")
    for x in range(40, 920, 24):
        for y in range(40, 480, 48):
            d16.line((x, y, x, y + 24), "#12432c")
            d16.ellipse((x - 3, y - 3, x + 3, y + 3), "gold")
    p16_arr = np.array(p16_base, float)
    binom_pngs = []
    for seed in (1, 2, 3):
        b = p16_arr.copy()
        b[35:505, 35:925] *= (
            0.75
            + 0.5 * np.random.default_rng(seed).binomial(12, 0.5, (470, 890, 1)) / 12
        )
        binom_pngs.append(
            _to_png(Image.fromarray(b.round().clip(0, 255).astype("uint8")))
        )
    assert M.compare_image(binom_pngs[0], binom_pngs[1]) is None
    assert M.compare_image(binom_pngs[0], binom_pngs[2]) is None
    assert (
        M.compare_image(
            _to_png(_add_noise(p16_base, 11, 1)), _to_png(_add_noise(p16_base, 11, 2))
        )
        is None
    )
    assert (
        M.compare_image(
            _to_png(_add_noise(p19[0], 11, 1)), _to_png(_add_noise(p19[0], 11, 2))
        )
        is None
    )

    # 4. Blind Codex subpixel translation: 0.25px (dx=1) & 0.50px (dx=2) on 105 outlines
    #    and 0.50px on populated 105-component board at 0°, 7°, 25° MUST PASS both ways.
    def _make_outlines(dx: int) -> bytes:
        a = Image.new("RGB", (1920, 1080), "#dedede")
        d = ImageDraw.Draw(a)
        d.rounded_rectangle((160 + dx, 180, 1760 + dx, 900), 40, "#12432c")
        for x in range(210, 1700, 100):
            for y in range(210, 840, 90):
                d.rectangle(
                    (x + dx, y + 30, x + 70 + dx, y + 64), outline="#efefef", width=4
                )
        return _to_png(a.resize((480, 270), Image.Resampling.LANCZOS))

    out0 = _make_outlines(0)
    for dx in (1, 2):
        out_dx = _make_outlines(dx)
        assert M.compare_image(out0, out_dx) is None
        assert M.compare_image(out_dx, out0) is None

    font = ImageFont.load_default(24)
    full_srcs = {}
    for dx in (0, 2):
        a = Image.new("RGB", (1920, 1080), "#dedede")
        d = ImageDraw.Draw(a)
        d.rounded_rectangle((160 + dx, 180, 1760 + dx, 900), 40, "#12432c")
        for i, x in enumerate(range(210, 1700, 100)):
            for j, y in enumerate(range(210, 840, 90)):
                d.text((x + dx, y), f"R{i * 7 + j}", font=font, fill="#efefef")
                d.rectangle(
                    (x + dx, y + 30, x + 70 + dx, y + 64), outline="#efefef", width=4
                )
                for u in (x + 5 + dx, x + 46 + dx):
                    d.rectangle((u, y + 34, u + 19, y + 60), "#debe31")
        full_srcs[dx] = a
    for ang in (0, 7, 25):
        f0 = (
            full_srcs[0].rotate(
                ang, resample=Image.Resampling.BICUBIC, fillcolor="#dedede"
            )
            if ang
            else full_srcs[0]
        )
        f2 = (
            full_srcs[2].rotate(
                ang, resample=Image.Resampling.BICUBIC, fillcolor="#dedede"
            )
            if ang
            else full_srcs[2]
        )
        p0 = _to_png(f0.resize((480, 270), Image.Resampling.LANCZOS))
        p2 = _to_png(f2.resize((480, 270), Image.Resampling.LANCZOS))
        assert M.compare_image(p0, p2) is None, f"ang={ang} 0 vs 0.5px"
        assert M.compare_image(p2, p0) is None, f"ang={ang} 0.5px vs 0"


def test_aud005_probe18_split_column_traces_and_aud009_1080p_mc_noise():
    """AUD-005 (Probe #18 boundary-centered 1px traces split 50/50 across 2 pixel columns,
    under both LANCZOS and BOX) + AUD-009 (Probe #10 1920x1080 binomial(12, 0.5) lighting
    noise & ±11 noise)."""
    from PIL import Image, ImageDraw

    def _to_png(im: Image.Image) -> bytes:
        buf = io.BytesIO()
        im.save(buf, "PNG")
        return buf.getvalue()

    # 1. Probe #18: boundary-centered (phase=0) and pixel-centered (phase=2) 1px traces
    #    under both LANCZOS and BOX MUST FAIL for both relocation (0 vs 1) & deletion (0 vs 2).
    for phase in (0, 2):
        raws = []
        for n in range(3):
            a = Image.new("RGB", (1920, 1080), "#dedede")
            d = ImageDraw.Draw(a)
            d.rounded_rectangle((100, 100, 1820, 980), 40, "#245f2c")
            for x in range(160 + phase, 1760, 24):
                for j, y in enumerate(range(160, 929, 192)):
                    if j % 2 == n and j < 4:
                        d.rectangle((x - 2, y, x + 1, y + 192), "#12432c")
                    d.ellipse((x - 8, y - 8, x + 7, y + 7), "gold")
            raws.append(a)
        for resample in (Image.Resampling.LANCZOS, Image.Resampling.BOX):
            pngs = [_to_png(im.resize((480, 270), resample)) for im in raws]
            for i, j in ((0, 1), (1, 0), (0, 2), (2, 0)):
                assert M.compare_image(pngs[i], pngs[j]) is not None, (
                    f"phase={phase} {resample} {i}->{j}"
                )
        # Positive control: BOX vs LANCZOS on the same phase MUST PASS both ways.
        p_l = _to_png(raws[0].resize((480, 270), Image.Resampling.LANCZOS))
        p_b = _to_png(raws[0].resize((480, 270), Image.Resampling.BOX))
        assert M.compare_image(p_l, p_b) is None
        assert M.compare_image(p_b, p_l) is None

    # 2. AUD-009 Probe #10: full HD 1920x1080 binomial(12, 0.5) lighting noise & ±11 noise PASS.
    hd = Image.new("RGB", (1920, 1080), "#888888")
    dhd = ImageDraw.Draw(hd)
    dhd.rounded_rectangle((25, 25, 1895, 1055), 10, "#245f2c")
    for x in range(40, 1880, 24):
        for y in range(40, 1020, 48):
            dhd.line((x, y, x, y + 24), "#12432c")
            dhd.ellipse((x - 3, y - 3, x + 3, y + 3), "gold")
    hd_arr = np.array(hd, float)
    hd_bin = []
    for seed in (1, 2, 3):
        b = hd_arr.copy()
        b[35:-35, 35:-35] *= (
            0.75
            + 0.5 * np.random.default_rng(seed).binomial(12, 0.5, (1010, 1850, 1)) / 12
        )
        hd_bin.append(_to_png(Image.fromarray(b.round().clip(0, 255).astype("uint8"))))
    assert M.compare_image(hd_bin[0], hd_bin[1]) is None
    assert M.compare_image(hd_bin[0], hd_bin[2]) is None
    r1, r2 = np.random.default_rng(1), np.random.default_rng(2)
    hd_i16 = np.asarray(hd, np.int16)
    hd_n1 = _to_png(
        Image.fromarray(
            np.clip(hd_i16 + r1.integers(-11, 12, size=hd_i16.shape), 0, 255).astype(
                np.uint8
            )
        )
    )
    hd_n2 = _to_png(
        Image.fromarray(
            np.clip(hd_i16 + r2.integers(-11, 12, size=hd_i16.shape), 0, 255).astype(
                np.uint8
            )
        )
    )
    assert M.compare_image(hd_n1, hd_n2) is None


def test_aud010_pad_array_multifilter_aa_passes_and_pad_edits_fail():
    """AUD-010 (Probes #11, #13, #15): Downsampling a 16x16 circular gold pad array (at
    10px and 12px pitch, with and without traces) with BOX, BILINEAR, BICUBIC, and LANCZOS
    MUST PASS in all pairs and both directions, while deleting, moving, or recolouring pads
    MUST FAIL in both directions."""
    from PIL import Image, ImageDraw

    def _to_png(im: Image.Image) -> bytes:
        buf = io.BytesIO()
        im.save(buf, "PNG")
        return buf.getvalue()

    def _make_array(
        pitch_hi: int = 48,
        with_traces: bool = False,
        drop_every: int = 0,
        shift_x: int = 0,
        pad_color: str = "gold",
    ) -> Image.Image:
        a = Image.new("RGB", (1920, 1080), "#dedede")
        d = ImageDraw.Draw(a)
        d.rounded_rectangle((100, 100, 1820, 980), 40, "#245f2c")
        xs = list(range(600, 600 + 16 * pitch_hi, pitch_hi))
        ys = list(range(180, 180 + 16 * pitch_hi, pitch_hi))
        for i, x in enumerate(xs):
            for j, y in enumerate(ys):
                if with_traces and j + 1 < len(ys) and j % 2 == 0:
                    d.line((x, y, x, y + pitch_hi), "#12432c", 8)
                if drop_every and (i + j) % drop_every == 0:
                    continue
                px = x + shift_x
                d.ellipse((px - 8, y - 8, px + 7, y + 7), pad_color)
        return a

    # 1. Exact Probe #15 (12px pitch), Probe #13 (10px pitch), Probe #11 (with traces):
    #    ALL filter pairs (BOX, BILINEAR, BICUBIC, LANCZOS) MUST PASS in both directions.
    filters = (
        Image.Resampling.BOX,
        Image.Resampling.BILINEAR,
        Image.Resampling.BICUBIC,
        Image.Resampling.LANCZOS,
    )
    base_12 = _make_array(48, with_traces=False)
    for src in (
        base_12,
        _make_array(40, with_traces=False),
        _make_array(48, with_traces=True),
    ):
        rendered = [_to_png(src.resize((480, 270), f)) for f in filters]
        for i in range(len(filters)):
            for j in range(i + 1, len(filters)):
                assert M.compare_image(rendered[i], rendered[j]) is None
                assert M.compare_image(rendered[j], rendered[i]) is None

    # 2. Negative controls on the same 16x16 array: deleted, moved, and recoloured pads FAIL.
    ref_box = _to_png(base_12.resize((480, 270), Image.Resampling.BOX))
    for bad_src in (
        _make_array(48, drop_every=4),  # 25% of pads deleted
        _make_array(48, shift_x=16),  # pads moved by 4 px
        _make_array(48, pad_color="#b0b8c0"),  # gold -> silver recoloured pads
    ):
        bad_png = _to_png(bad_src.resize((480, 270), Image.Resampling.BOX))
        assert M.compare_image(ref_box, bad_png) is not None
        assert M.compare_image(bad_png, ref_box) is not None

    # 3. Probe #16 & #14: Through-hole annular pads (gold ring + #dedede hole) + traces + IC
    #    at 10px, 12px, 16px pitch MUST PASS across all 4 filters in both directions, while
    #    missing drill holes or removed traces MUST FAIL both ways.
    def _make_p16(holes: bool = True, traces: bool = True) -> Image.Image:
        a = Image.new("RGB", (1920, 1080), "#dedede")
        d = ImageDraw.Draw(a)
        d.rounded_rectangle((100, 100, 1820, 980), 40, "#245f2c")
        pads = [(x, y) for x in range(300, 1621, 48) for y in (220, 268, 812, 860)]
        if traces:
            for x, y in pads:
                d.line((x, y, 960, 540), "#247532", 5)
        d.rectangle((780, 390, 1140, 690), "#191919")
        for x, y in pads:
            d.ellipse((x - 12, y - 12, x + 11, y + 11), "gold")
            if holes:
                d.ellipse((x - 6, y - 6, x + 5, y + 5), "#dedede")
        return a

    p16 = _make_p16()
    p16_rendered = [_to_png(p16.resize((480, 270), f)) for f in filters]
    for i in range(len(filters)):
        for j in range(i + 1, len(filters)):
            assert M.compare_image(p16_rendered[i], p16_rendered[j]) is None
            assert M.compare_image(p16_rendered[j], p16_rendered[i]) is None

    for pitch_hi in (40, 48, 64):
        arr = Image.new("RGB", (1920, 1080), "#dedede")
        da = ImageDraw.Draw(arr)
        da.rounded_rectangle((100, 100, 1820, 980), 40, "#245f2c")
        for x in range(300, 1620, pitch_hi):
            for y in range(200, 880, pitch_hi):
                da.ellipse((x - 12, y - 12, x + 11, y + 11), "gold")
                da.ellipse((x - 6, y - 6, x + 5, y + 5), "#dedede")
        pb = _to_png(arr.resize((480, 270), Image.Resampling.BILINEAR))
        pl = _to_png(arr.resize((480, 270), Image.Resampling.LANCZOS))
        assert M.compare_image(pb, pl) is None
        assert M.compare_image(pl, pb) is None

    p16_lanc = p16_rendered[3]
    for bad_p16 in (_make_p16(holes=False), _make_p16(traces=False)):
        bp = _to_png(bad_p16.resize((480, 270), Image.Resampling.LANCZOS))
        assert M.compare_image(p16_lanc, bp) is not None
        assert M.compare_image(bp, p16_lanc) is not None


def test_oracle_stream_wxlog_reload_and_generated_headers(tmp_path: Path):
    """Live KiCad 10.0.8 oracle parity: wxLog HH:MM:SS: prefixes and `Reload time` durations
    normalise on streams only (never inside files), and stats/netlist timestamp headers
    normalise without weakening body checks."""
    # 1. wxLog stderr timestamps & Reload time stdout durations (stream-only)
    assert (
        C.compare_stream(
            "00:13:02: Warning: Board outline is malformed.\n",
            "13:12:52: Warning: Board outline is malformed.\n",
            "/e",
            "/g",
            stream="stderr",
        )
        is None
    )
    assert (
        N.normalise("13:12:52: Warning: x\n", "/e", is_stream=False, ext=".txt")
        == "13:12:52: Warning: x\n"
    )
    assert (
        C.compare_stream(
            "Reload time 9.736 s\n",
            "Reload time 1.024 s\n",
            "/e",
            "/g",
            stream="stdout",
        )
        is None
    )
    assert (
        N.normalise("Reload time 9.736 s\n", "/e", is_stream=False, ext=".txt")
        == "Reload time 9.736 s\n"
    )

    # 2. Generated timestamp headers in stats.txt, net.allegro, net.cadstar, net.orcadpcb2
    cases = [
        (
            "out/stats.txt",
            "Board\n- Date: Fri Nov 27 23:03:26 2026\n- Pads: 12\n",
            "Board\n- Date: Thu Dec 24 13:55:10 2026\n- Pads: 12\n",
            "Board\n- Date: Thu Dec 24 13:55:10 2026\n- Pads: 99\n",
        ),
        (
            "out/net.allegro",
            "(Netlist\n(Date: 2026-11-27T23:04:21)\nR1\n)\n",
            "(Netlist\n(Date: 2026-12-24T13:55:10)\nR1\n)\n",
            "(Netlist\n(Date: 2026-12-24T13:55:10)\nR2\n)\n",
        ),
        (
            "out/net.cadstar",
            ".HEA\n.TIM 2026-11-27T23:04:19\n.APP KiCad\n",
            ".HEA\n.TIM 2026-12-24T13:55:10\n.APP KiCad\n",
            ".HEA\n.TIM 2026-12-24T13:55:10\n.APP Other\n",
        ),
        (
            "out/net.orcadpcb2",
            "( { EESchema Netlist Version 1.1 created  2026-11-27T23:04:22 }\n( 1 R1 )\n)\n",
            "( { EESchema Netlist Version 1.1 created  2026-12-24T13:55:10 }\n( 1 R1 )\n)\n",
            "( { EESchema Netlist Version 1.1 created  2026-12-24T13:55:10 }\n( 1 R9 )\n)\n",
        ),
    ]
    for rel, exp, ok, bad in cases:
        p = tmp_path / rel.replace("/", "_")
        p.write_text(ok, encoding="utf-8")
        assert C.compare_file(exp.encode(), str(p), rel, "/e", "/g") is None
        p.write_text(bad, encoding="utf-8")
        assert C.compare_file(exp.encode(), str(p), rel, "/e", "/g") is not None


def test_oracle_ply_generated_at_header_timestamp(tmp_path: Path):
    """KiCad 10.0.8 PLY exports embed `comment generated_at:comment <ISO>` in the header:
    normalise only the ISO timestamp on that header line in both ASCII and binary PLY."""
    asc_tpl = (
        "ply\n"
        "format ascii 1.0\n"
        "comment pcb_name:comment {name}\n"
        "comment generated_at:{gen}\n"
        "element vertex 1\n"
        "property float x\n"
        "property float y\n"
        "property float z\n"
        "end_header\n"
        "1.0 2.0 3.0\n"
    )
    e_asc = asc_tpl.format(name="board", gen="comment 2026-11-27T23:04:19")
    g_asc = asc_tpl.format(name="board", gen="comment 2026-12-24T14:22:25")
    bad_name = asc_tpl.format(name="other", gen="comment 2026-12-24T14:22:25")
    bad_gen = asc_tpl.format(name="board", gen="comment tampered")
    assert M.compare_ascii_ply(e_asc, g_asc) is None
    assert M.compare_ascii_ply(e_asc, bad_name) is not None
    assert M.compare_ascii_ply(e_asc, bad_gen) is not None

    bin_hdr = (
        "ply\n"
        "format binary_little_endian 1.0\n"
        "comment pcb_name:comment {name}\n"
        "comment generated_at:{gen}\n"
        "element vertex 1\n"
        "property float x\n"
        "end_header\n"
    )
    body = struct.pack("<f", 1.5)
    e_bin = (
        bin_hdr.format(name="board", gen="comment 2026-11-27T23:04:19").encode() + body
    )
    g_bin = (
        bin_hdr.format(name="board", gen="comment 2026-12-24T14:22:25").encode() + body
    )
    b_bin = (
        bin_hdr.format(name="other", gen="comment 2026-12-24T14:22:25").encode() + body
    )
    assert M.compare_binary_ply(e_bin, g_bin) is None
    assert M.compare_binary_ply(e_bin, b_bin) is not None


def test_oracle_drc_kicad10_zones_aliases_arcs_creepage_and_del_via(tmp_path: Path):
    """Live KiCad 10.0.8 DRC parity for: (zone (net "...")), {slash} net escapes, custom
    copper layer aliases, Track (arc) center positions, coincident F.Cu/B.Cu deleted-via
    endpoints, and island-level creepage representative segments."""
    u1 = "11111111-1111-4111-8111-111111111111"
    u2 = "22222222-2222-4222-8222-222222222222"
    u3 = "33333333-3333-4333-8333-333333333333"
    u4 = "44444444-4444-4444-8444-444444444444"
    u5 = "55555555-5555-4555-8555-555555555555"
    u6 = "66666666-6666-4666-8666-666666666666"
    u7 = "77777777-7777-4777-8777-777777777777"
    u8 = "88888888-8888-4888-8888-888888888888"

    board_txt = (
        "(kicad_pcb (version 20260101)\n"
        '  (layers (0 "F.Cu" signal "F_SIG.Cu") (2 "B.Cu" signal "bottom_layer"))\n'
        '  (net 0 "") (net 1 "GND") (net 2 "/VPP{slash}MCLR") (net 3 "/L") (net 4 "/N")\n'
        '  (footprint "R:R" (layer "F.Cu") (at 10 10) (property "Reference" "R1")\n'
        f'    (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net "GND") (uuid "{u1}")))\n'
        '  (footprint "R:R" (layer "F.Cu") (at 50 10) (property "Reference" "R2")\n'
        f'    (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net "GND") (uuid "{u2}")))\n'
        f'  (zone (net "GND") (layers "F.Cu" "B.Cu") (uuid "{u3}")\n'
        "    (polygon (pts (xy 8 8) (xy 25 8) (xy 25 25) (xy 8 25)))\n"
        '    (filled_polygon (layer "F.Cu") (pts (xy 9 9) (xy 24 9) (xy 24 24) (xy 9 24))))\n'
        # Deleted-via coincident (30, 30) on F.Cu vs B.Cu with {slash} net + arc on B.Cu
        f'  (segment (start 20 30) (end 30 30) (width 0.25) (layer "F.Cu") (net "/VPP{{slash}}MCLR") (uuid "{u4}"))\n'
        f'  (segment (start 30 30) (end 41 30) (width 0.25) (layer "B.Cu") (net "/VPP{{slash}}MCLR") (uuid "{u5}"))\n'
        f'  (arc (start 41 30) (mid 40.7071 30.7071) (end 40 31) (width 0.25) (layer "B.Cu") (net "/VPP{{slash}}MCLR") (uuid "{u6}"))\n'
        # Creepage pair on /L vs /N: close segments at x=100..105, representative segment on /N extends to y=120
        f'  (segment (start 100 100) (end 100 105) (width 0.5) (layer "F.Cu") (net "/L") (uuid "{u7}"))\n'
        f'  (segment (start 105 100) (end 105 110) (width 0.5) (layer "F.Cu") (net "/N") (uuid "{u8}"))\n'
        '  (segment (start 105 110) (end 118 110) (width 0.5) (layer "F.Cu") (net "/N"))\n'
        ")\n"
    )
    ctx = N.build_report_context(boards=[("b.kicad_pcb", board_txt)])
    assert ctx is not None
    board = ctx.select_board("b.kicad_pcb")
    assert board is not None

    # 1. Custom copper layer alias + KiCad 10 zone net + Track (arc) center resolution
    assert N.resolve_board_item(
        "Pad 1 [GND] of R1 on F_SIG.Cu", 10.0, 10.0, u1, "unconnected_items", board
    ) == ("pad", 0)
    assert (
        N.resolve_board_item(
            "Pad 1 [GND] of R1 on B.Cu", 10.0, 10.0, u1, "unconnected_items", board
        )
        is None
    )
    assert N.resolve_board_item(
        "Zone [GND] on F.Cu and B.Cu, priority 1",
        15.0,
        15.0,
        u3,
        "unconnected_items",
        board,
    ) == ("zone_poly", 0)
    assert N.resolve_board_item(
        "Track [/VPP/MCLR] on bottom_layer, length 11.0 mm",
        30.0,
        30.0,
        u5,
        "unconnected_items",
        board,
    ) == ("track", 1)
    assert N.resolve_board_item(
        "Track (arc) [/VPP/MCLR] on bottom_layer, length 1.57 mm",
        40.0,
        30.0,
        u6,
        "unconnected_items",
        board,
    ) == ("arc", 0)

    # 2. Deleted-via coincident (30, 30) F.Cu vs B.Cu matches alternative endpoint on same islands
    exp_drc = {
        "$schema": "https://schemas.kicad.org/drc.v1.json",
        "coordinate_units": "mm",
        "source": "b.kicad_pcb",
        "violations": [
            {
                "type": "creepage",
                "description": "Creepage violation (rule 'mains1' creepage 10.0000 mm; actual 5.2000 mm)",
                "severity": "error",
                "items": [
                    {
                        "description": "Track [/L] on F_SIG.Cu, length 5.0 mm",
                        "pos": {"x": 100.0, "y": 100.0},
                        "uuid": u7,
                    },
                    {
                        "description": "Track [/N] on F_SIG.Cu, length 10.0 mm",
                        "pos": {"x": 105.0, "y": 100.0},
                        "uuid": u8,
                    },
                ],
            }
        ],
        "unconnected_items": [
            {
                "type": "unconnected_items",
                "description": "Missing connection between items",
                "severity": "error",
                "items": [
                    {
                        "description": "Track [/VPP/MCLR] on F_SIG.Cu, length 10.0 mm",
                        "pos": {"x": 30.0, "y": 30.0},
                        "uuid": u4,
                    },
                    {
                        "description": "Track [/VPP/MCLR] on bottom_layer, length 11.0 mm",
                        "pos": {"x": 30.0, "y": 30.0},
                        "uuid": u5,
                    },
                ],
            }
        ],
    }
    got_alt = json.loads(json.dumps(exp_drc))
    # Representative further segment on /N island + arc on B.Cu island
    got_alt["violations"][0]["items"][1] = {
        "description": "Track [/N] on F_SIG.Cu, length 13.0 mm",
        "pos": {"x": 118.0, "y": 110.0},
        "uuid": "99999999-9999-4999-8999-999999999999",
    }
    got_alt["unconnected_items"][0]["items"][1] = {
        "description": "Track (arc) [/VPP/MCLR] on bottom_layer, length 1.57 mm",
        "pos": {"x": 40.0, "y": 30.0},
        "uuid": u6,
    }
    gp = tmp_path / "drc_alt.json"
    gp.write_text(json.dumps(got_alt), encoding="utf-8")
    assert (
        C.compare_file(
            json.dumps(exp_drc).encode(),
            str(gp),
            "out/drc.json",
            "/e",
            "/g",
            report_context_loader=lambda: ctx,
        )
        is None
    )

    # Negative: creepage actual > rule minimum (10.0 mm) MUST still fail
    bad_creep = json.loads(json.dumps(exp_drc))
    bad_creep["violations"][0]["description"] = (
        "Creepage violation (rule 'mains1' creepage 10.0000 mm; actual 12.0000 mm)"
    )
    gp.write_text(json.dumps(bad_creep), encoding="utf-8")
    assert (
        C.compare_file(
            json.dumps(exp_drc).encode(),
            str(gp),
            "out/drc.json",
            "/e",
            "/g",
            report_context_loader=lambda: ctx,
        )
        is not None
    )


def test_oracle_easyeda_edge_cuts_arc_seam_healing(tmp_path: Path):
    """EasyEDA Standard Edge.Cuts order-dependent outline seam snapping (n03804): open
    mutual-pair seam <= 0.1 mm matches its exact midpoint-healed counterpart in both
    directions, while an asymmetric shift beyond 1e-3 mm still fails."""

    def _board(*arcs: tuple[float, float, float, float, float, float]) -> bytes:
        body = "\n".join(
            f"  (gr_arc (start {a[0]:.6f} {a[1]:.6f}) (mid {a[2]:.6f} {a[3]:.6f}) "
            f'(end {a[4]:.6f} {a[5]:.6f}) (stroke (width 0.254) (type default)) (layer "Edge.Cuts"))'
            for a in arcs
        )
        return (
            '(kicad_pcb (version 20241229) (layers (0 "F.Cu" signal) (44 "Edge.Cuts" user)) '
            f'(net 0 "")\n{body}\n)\n'
        ).encode()

    open_b = _board(
        (169.7039, 115.9093, 169.709635, 115.910448, 169.7145, 115.9137),
        (173.18, 112.3588, 172.138472, 114.873272, 169.624, 115.9148),
    )
    healed_b = _board(
        (169.66395, 115.91205, 169.709635, 115.910448, 169.7145, 115.9137),
        (173.18, 112.3588, 172.138472, 114.873272, 169.66395, 115.91205),
    )
    shifted_b = _board(
        (169.66395, 115.91205, 169.709635, 115.910448, 169.7145, 115.9137),
        (173.18, 112.3588, 172.138472, 114.873272, 169.680, 115.91205),
    )
    p = tmp_path / "seam.kicad_pcb"
    p.write_bytes(healed_b)
    assert (
        C.compare_invariant_file(open_b, str(p), "out/board.kicad_pcb", "/e", "/g")
        is None
    )
    p.write_bytes(open_b)
    assert (
        C.compare_invariant_file(healed_b, str(p), "out/board.kicad_pcb", "/e", "/g")
        is None
    )
    p.write_bytes(shifted_b)
    assert (
        C.compare_invariant_file(healed_b, str(p), "out/board.kicad_pcb", "/e", "/g")
        is not None
    )

    # Codex lock-check regression #1: closed Edge.Cuts arcs already touching vertical
    # gr_lines at (1.96, 0) and (2.04, 0) MUST NOT be snapped together to (2.0, 0).
    def _board_with_lines(x_left: float, x_right: float) -> bytes:
        return (
            '(kicad_pcb (version 20241229) (layers (0 "F.Cu" signal) (44 "Edge.Cuts" user)) '
            '(net 0 "")\n'
            '  (gr_line (start 1.96 0) (end 1.96 -5) (stroke (width 0.254) (type default)) (layer "Edge.Cuts"))\n'
            '  (gr_line (start 2.04 0) (end 2.04 -5) (stroke (width 0.254) (type default)) (layer "Edge.Cuts"))\n'
            f'  (gr_arc (start 0 0) (mid 0.98 0.5) (end {x_left:.6f} 0) (stroke (width 0.254) (type default)) (layer "Edge.Cuts"))\n'
            f'  (gr_arc (start {x_right:.6f} 0) (mid 3.02 0.5) (end 4 0) (stroke (width 0.254) (type default)) (layer "Edge.Cuts"))\n'
            ")\n"
        ).encode()

    p.write_bytes(_board_with_lines(2.0, 2.0))
    assert (
        C.compare_invariant_file(
            _board_with_lines(1.96, 2.04), str(p), "out/board.kicad_pcb", "/e", "/g"
        )
        is not None
    )


def test_codex_lock_check_zone_layers_and_collinear_creepage():
    """Codex lock-check regressions #2 and #3:
    - An F.Cu-only GND zone must reject `Zone [GND] on F.Cu, B.Cu` (fabricated extra layer),
      while a genuine F.Cu+B.Cu zone accepts it.
    - Collinear 0.1 mm tracks without a cutout (`d_island == actual == 0.2 mm`) must reject
      substituting outer tracks (`d = 2.2 mm`) for the actual inner creepage pair."""
    u_z1 = "aaaaaaaa-1111-4111-8111-111111111111"
    u_z2 = "bbbbbbbb-2222-4222-8222-222222222222"
    board_txt = (
        "(kicad_pcb (version 20260101)\n"
        '  (layers (0 "F.Cu" signal) (2 "B.Cu" signal))\n'
        '  (net 0 "") (net 1 "GND") (net 2 "A") (net 3 "B")\n'
        f'  (zone (net "GND") (layer "F.Cu") (uuid "{u_z1}")\n'
        "    (polygon (pts (xy 0 0) (xy 10 0) (xy 10 10) (xy 0 10)))\n"
        '    (filled_polygon (layer "F.Cu") (pts (xy 1 1) (xy 9 1) (xy 9 9) (xy 1 9))))\n'
        f'  (zone (net "GND") (layers "F.Cu" "B.Cu") (uuid "{u_z2}")\n'
        "    (polygon (pts (xy 20 0) (xy 30 0) (xy 30 10) (xy 20 10)))\n"
        '    (filled_polygon (layer "F.Cu") (pts (xy 21 1) (xy 29 1) (xy 29 9) (xy 21 9))))\n'
        '  (segment (start 0 1) (end 1 1) (width 0.1) (layer "F.Cu") (net "A"))\n'
        '  (segment (start 1 1) (end 2 1) (width 0.1) (layer "F.Cu") (net "A"))\n'
        '  (segment (start 2.3 1) (end 3.3 1) (width 0.1) (layer "F.Cu") (net "B"))\n'
        '  (segment (start 3.3 1) (end 4.3 1) (width 0.1) (layer "F.Cu") (net "B"))\n'
        ")\n"
    )
    ctx = N.build_report_context(boards=[("b.kicad_pcb", board_txt)])
    assert ctx is not None
    board = ctx.select_board("b.kicad_pcb")
    assert board is not None

    # Regression #2: F.Cu-only zone rejects fabricated extra B.Cu layer; F.Cu+B.Cu zone accepts
    assert (
        N.resolve_board_item(
            "Zone [GND] on F.Cu, B.Cu", 5.0, 5.0, u_z1, "unconnected_items", board
        )
        is None
    )
    assert N.resolve_board_item(
        "Zone [GND] on F.Cu", 5.0, 5.0, u_z1, "unconnected_items", board
    ) == ("zone_poly", 0)
    assert N.resolve_board_item(
        "Zone [GND] on F.Cu and B.Cu", 25.0, 5.0, u_z2, "unconnected_items", board
    ) == ("zone_poly", 1)

    # Regression #3: Collinear tracks with no cutout (d_island == actual == 0.2 mm) reject
    # outer tracks (d_pair = 2.2 mm)
    desc = "[creepage]: Creepage violation (rule 'c1' creepage 0.5000 mm; actual 0.2000 mm)"
    inner = [
        ("Track [A] on F.Cu, length 1.0000 mm", 1.5, 1.0, None),
        ("Track [B] on F.Cu, length 1.0000 mm", 2.8, 1.0, None),
    ]
    outer = [
        ("Track [A] on F.Cu, length 1.0000 mm", 0.5, 1.0, None),
        ("Track [B] on F.Cu, length 1.0000 mm", 3.8, 1.0, None),
    ]
    assert N.creepage_pair_matches(inner, inner, desc, desc, ctx, "b.kicad_pcb")
    assert not N.creepage_pair_matches(inner, outer, desc, desc, ctx, "b.kicad_pcb")


def test_oracle_final4_exposed_track_mask_corner_length_and_multi_island_zone():
    """Live KiCad 10.0.8 oracle parity for the final 4 DRC cases:
    - Exposed/tinned tracks with `(layers "F.Cu" "F.Mask") (solder_mask_margin ...)`
      contribute solder-mask apertures (`c26150` / `issue18878`).
    - Multi-track corners disambiguate via `, length <L> <unit>` (`c28292` /
      `creepage_malformed_edge`).
    - Multi-island zones whose `ZONE::GetPosition()` reports the outline anchor match
      any of that specific zone's own filled islands symmetrically (`c03268`/`c03269` /
      `interf_u`) without allowing unrelated or collapsed islands."""
    u_z = "cccccccc-3333-4333-8333-333333333333"
    board_txt = (
        "(kicad_pcb (version 20260101)\n"
        '  (layers (0 "F.Cu" signal) (2 "B.Cu" signal))\n'
        '  (net 0 "") (net 1 "SPI_MOSI") (net 2 "SPI_SSEL") (net 3 "SPI_FAR")'
        '  (net 4 "GND") (net 5 "HV")\n'
        # 1. Exposed F.Mask track (SPI_MOSI) bridging adjacent SPI_SSEL (1.1 mm away), not SPI_FAR (50 mm)
        '  (segment (start 32.25 10) (end 32.25 40) (width 0.2) (layers "F.Cu" "F.Mask") (solder_mask_margin 1) (net "SPI_MOSI"))\n'
        '  (segment (start 33.35 10) (end 33.35 40) (width 0.2) (layer "F.Cu") (net "SPI_SSEL"))\n'
        '  (segment (start 83.35 10) (end 83.35 40) (width 0.2) (layer "F.Cu") (net "SPI_FAR"))\n'
        # 2. Corner with a 27.84 mm track (earlier) and a 0.43 mm track meeting at (74.88, 107.41)
        '  (segment (start 94.57 87.72) (end 74.88 107.41) (width 0.2) (layer "F.Cu") (net "GND"))\n'
        '  (segment (start 74.88 107.84) (end 86.00 107.84) (width 0.2) (layer "F.Cu") (net "GND"))\n'
        '  (segment (start 74.88 107.41) (end 74.88 107.84) (width 0.2) (layer "F.Cu") (net "GND"))\n'
        '  (footprint "R:R" (layer "F.Cu") (at 71.43 109.39) (property "Reference" "R1")\n'
        '    (pad "1" thru_hole circle (at 0 0) (size 1.4 1.4) (layers "*.Cu") (net "HV")))\n'
        # 3. Multi-island GND zone (island A at x=10..15 touching R10, island B at x=30..35 touching R20) + isolated R30
        '  (footprint "R:R" (layer "F.Cu") (at 12 12) (property "Reference" "R10")\n'
        '    (pad "1" smd rect (at 0 0) (size 1 1) (layers "B.Cu") (net "GND")))\n'
        '  (footprint "R:R" (layer "F.Cu") (at 32 12) (property "Reference" "R20")\n'
        '    (pad "1" smd rect (at 0 0) (size 1 1) (layers "B.Cu") (net "GND")))\n'
        '  (footprint "R:R" (layer "F.Cu") (at 60 12) (property "Reference" "R30")\n'
        '    (pad "1" smd rect (at 0 0) (size 1 1) (layers "B.Cu") (net "GND")))\n'
        f'  (zone (net "GND") (layer "B.Cu") (uuid "{u_z}")\n'
        "    (polygon (pts (xy 10 10) (xy 40 10) (xy 40 20) (xy 10 20)))\n"
        '    (filled_polygon (layer "B.Cu") (pts (xy 10 10) (xy 15 10) (xy 15 15) (xy 10 15)))\n'
        '    (filled_polygon (layer "B.Cu") (pts (xy 30 10) (xy 35 10) (xy 35 15) (xy 30 15))))\n'
        ")\n"
    )
    ctx = N.build_report_context(boards=[("b.kicad_pcb", board_txt)])
    assert ctx is not None
    board = ctx.select_board("b.kicad_pcb")
    assert board is not None

    # 1. Exposed F.Mask track bridges adjacent track, rejects distant track
    bridge_hdr = "[solder_mask_bridge]: Front solder mask aperture bridges items with different nets"
    ok_bridge = [
        ("Track [SPI_MOSI] on F.Cu, length 30.0000 mm", 32.25, 10.0, None),
        ("Track [SPI_SSEL] on F.Cu, length 30.0000 mm", 33.35, 10.0, None),
    ]
    bad_bridge = [
        ("Track [SPI_MOSI] on F.Cu, length 30.0000 mm", 32.25, 10.0, None),
        ("Track [SPI_FAR] on F.Cu, length 30.0000 mm", 83.35, 10.0, None),
    ]
    assert N.solder_mask_bridge_matches(
        ok_bridge, ok_bridge, bridge_hdr, ctx, "b.kicad_pcb"
    )
    assert not N.solder_mask_bridge_matches(
        ok_bridge, bad_bridge, bridge_hdr, ctx, "b.kicad_pcb"
    )

    # 2. Corner track length disambiguation (0.0169 in == 0.43 mm -> track index 5, not 3)
    assert N.resolve_board_item(
        "Track [GND] on F.Cu, length 0.0169 in",
        74.88,
        107.41,
        None,
        "creepage",
        board,
    ) == ("track", 5)
    # Codex lock-check: wrong stated track length (1 mm vs 0.43 mm / 27.84 mm) MUST return None
    assert (
        N.resolve_board_item(
            "Track [GND] on F.Cu, length 1.0000 mm",
            74.88,
            107.41,
            None,
            "creepage",
            board,
        )
        is None
    )
    cdesc = "[creepage]: Creepage violation (rule 'GND-HV_CRE' creepage 0.3150 in; actual 0.1174 in)"
    c_a = [
        ("Track [GND] on F.Cu, length 0.4378 in", 74.88, 107.84, None),
        ("PTH pad 1 [HV] of R1", 71.43, 109.39, None),
    ]
    c_b = [
        ("Track [GND] on F.Cu, length 0.0169 in", 74.88, 107.41, None),
        ("PTH pad 1 [HV] of R1", 71.43, 109.39, None),
    ]
    assert N.creepage_pair_matches(c_a, c_b, cdesc, cdesc, ctx, "b.kicad_pcb")
    assert N.creepage_pair_matches(c_b, c_a, cdesc, cdesc, ctx, "b.kicad_pcb")

    # 3. Multi-island zone anchor (10, 10) matches island B (R20) symmetrically in both directions,
    #    while omitting R30 fails.
    p_pad = [
        (
            ("Pad 1 [GND] of R10 on B.Cu", 12.0, 12.0, None),
            ("Pad 1 [GND] of R30 on B.Cu", 60.0, 12.0, None),
        ),
        (
            ("Pad 1 [GND] of R20 on B.Cu", 32.0, 12.0, None),
            ("Pad 1 [GND] of R30 on B.Cu", 60.0, 12.0, None),
        ),
    ]
    p_zone = [
        (
            ("Pad 1 [GND] of R10 on B.Cu", 12.0, 12.0, None),
            ("Pad 1 [GND] of R30 on B.Cu", 60.0, 12.0, None),
        ),
        (
            ("Zone [GND] on B.Cu, priority 0", 10.0, 10.0, u_z),
            ("Pad 1 [GND] of R30 on B.Cu", 60.0, 12.0, None),
        ),
    ]
    p_bad_omit_r30 = [
        (
            ("Pad 1 [GND] of R10 on B.Cu", 12.0, 12.0, None),
            ("Pad 1 [GND] of R20 on B.Cu", 32.0, 12.0, None),
        ),
        (
            ("Zone [GND] on B.Cu, priority 0", 10.0, 10.0, u_z),
            ("Pad 1 [GND] of R20 on B.Cu", 32.0, 12.0, None),
        ),
    ]
    assert N.unconnected_components_match(p_pad, p_zone, ctx, "b.kicad_pcb")
    assert N.unconnected_components_match(p_zone, p_pad, ctx, "b.kicad_pcb")
    assert not N.unconnected_components_match(p_pad, p_bad_omit_r30, ctx, "b.kicad_pcb")

    # 4. Codex lock-check: 6-island and 10-island multi-island zone forests MUST match
    #    symmetrically in both directions without exhausting search budget, while missing
    #    an island still fails.
    for n_islands in (6, 10):
        u_mz = "dddddddd-4444-4444-8444-444444444444"
        fps_str = "\n".join(
            f'  (footprint "R:R" (layer "F.Cu") (at {10 * (i + 1) + 2} 12) (property "Reference" "R{i}") '
            f'(pad "1" smd rect (at 0 0) (size 1 1) (layers "B.Cu") (net "GND")))'
            for i in range(n_islands)
        )
        iso_x = 10 * (n_islands + 1) + 2
        iso_fp = (
            f'  (footprint "R:R" (layer "F.Cu") (at {iso_x} 12) (property "Reference" "RISO") '
            f'(pad "1" smd rect (at 0 0) (size 1 1) (layers "B.Cu") (net "GND")))'
        )
        fpolys = "\n".join(
            f'    (filled_polygon (layer "B.Cu") (pts (xy {10 * (i + 1)} 10) (xy {10 * (i + 1) + 5} 10) '
            f"(xy {10 * (i + 1) + 5} 15) (xy {10 * (i + 1)} 15)))"
            for i in range(n_islands)
        )
        mz_board = (
            '(kicad_pcb (version 20260101) (layers (0 "F.Cu" signal) (2 "B.Cu" signal))\n'
            '  (net 0 "") (net 1 "GND")\n'
            f"{fps_str}\n{iso_fp}\n"
            f'  (zone (net "GND") (layer "B.Cu") (uuid "{u_mz}")\n'
            f"    (polygon (pts (xy 10 10) (xy {10 * n_islands + 6} 10) "
            f"(xy {10 * n_islands + 6} 20) (xy 10 20)))\n"
            f"{fpolys})\n)\n"
        )
        mctx = N.build_report_context(boards=[("mz.kicad_pcb", mz_board)])
        assert mctx is not None
        iso_item = ("Pad 1 [GND] of RISO on B.Cu", float(iso_x), 12.0, None)
        zone_item = ("Zone [GND] on B.Cu, priority 0", 10.0, 10.0, u_mz)
        pad_edges = [
            (
                (f"Pad 1 [GND] of R{i} on B.Cu", float(10 * (i + 1) + 2), 12.0, None),
                iso_item,
            )
            for i in range(n_islands)
        ]
        zone_edges = [(zone_item, iso_item) for _ in range(n_islands)]
        assert N.unconnected_components_match(
            pad_edges, zone_edges, mctx, "mz.kicad_pcb"
        )
        assert N.unconnected_components_match(
            zone_edges, pad_edges, mctx, "mz.kicad_pcb"
        )
        # Negative: dropping RISO by connecting only zone-to-R0 fails
        bad_edges = [
            (zone_item, ("Pad 1 [GND] of R0 on B.Cu", 12.0, 12.0, None))
            for _ in range(n_islands)
        ]
        assert not N.unconnected_components_match(
            pad_edges, bad_edges, mctx, "mz.kicad_pcb"
        )


def _make_minimal_elf64(
    *,
    build_id: bytes | None = None,
    needed: tuple[str, ...] = (),
    soname: str | None = None,
    extra_payload: bytes = b"",
) -> bytes:
    """Build a minimal valid 64-bit little-endian ELF with optional PT_NOTE (GNU Build-ID),
    PT_DYNAMIC (DT_NEEDED/DT_SONAME), and PT_LOAD payload (with e_shnum=0 like a ptrace dump)."""
    import struct

    # Layout:
    # 0x000: ELF64 header (64 bytes)
    # 0x040: Program headers (up to 3 * 56 = 168 bytes -> ends at 0x0E8, pad to 0x200)
    # 0x200: PT_NOTE (if build_id)
    # 0x300: .dynstr (if needed or soname)
    # 0x600: PT_DYNAMIC (if needed or soname)
    # 0x800: extra_payload (inside PT_LOAD covering the whole file)
    buf = bytearray(0x800)
    note_off, note_sz = 0, 0
    if build_id is not None:
        note_off = 0x200
        name = b"GNU\x00"
        note = (
            struct.pack("<III", len(name), len(build_id), 3)
            + name
            + build_id
            + b"\x00" * ((-len(build_id)) % 4)
        )
        buf[note_off : note_off + len(note)] = note
        note_sz = len(note)

    dyn_off, dyn_sz = 0, 0
    if needed or soname:
        strtab_off = 0x300
        strtab = bytearray(b"\x00")
        dyn_entries: list[tuple[int, int]] = []
        for lib in needed:
            off_in_str = len(strtab)
            strtab.extend(lib.encode("utf-8") + b"\x00")
            dyn_entries.append((1, off_in_str))  # DT_NEEDED
        if soname:
            off_in_str = len(strtab)
            strtab.extend(soname.encode("utf-8") + b"\x00")
            dyn_entries.append((14, off_in_str))  # DT_SONAME
        buf[strtab_off : strtab_off + len(strtab)] = strtab
        dyn_entries.append((5, strtab_off))  # DT_STRTAB (vaddr == file offset)
        dyn_entries.append((10, len(strtab)))  # DT_STRSZ
        dyn_entries.append((0, 0))  # DT_NULL
        dyn_off = 0x600
        dyn_bytes = b"".join(struct.pack("<qQ", tag, val) for tag, val in dyn_entries)
        buf[dyn_off : dyn_off + len(dyn_bytes)] = dyn_bytes
        dyn_sz = len(dyn_bytes)

    buf.extend(extra_payload)
    total_sz = len(buf)

    phdrs: list[bytes] = [
        # PT_LOAD covering entire file at vaddr=0
        struct.pack("<IIQQQQQQ", 1, 5, 0, 0, 0, total_sz, total_sz, 0x1000)
    ]
    if note_sz:
        phdrs.append(
            struct.pack(
                "<IIQQQQQQ", 4, 4, note_off, note_off, note_off, note_sz, note_sz, 4
            )
        )
    if dyn_sz:
        phdrs.append(
            struct.pack("<IIQQQQQQ", 2, 6, dyn_off, dyn_off, dyn_off, dyn_sz, dyn_sz, 8)
        )
    ph_off = 64
    ph_blob = b"".join(phdrs)
    buf[ph_off : ph_off + len(ph_blob)] = ph_blob

    ehdr = bytearray(64)
    ehdr[0:4] = b"\x7fELF"
    ehdr[4] = 2  # 64-bit
    ehdr[5] = 1  # little-endian
    ehdr[6] = 1  # EV_CURRENT
    struct.pack_into("<HHI", ehdr, 16, 3, 62, 1)  # ET_DYN, EM_X86_64, EV_CURRENT
    struct.pack_into("<QQQ", ehdr, 24, 0, ph_off, 0)
    struct.pack_into("<IHHHHHH", ehdr, 48, 0, 64, 56, len(phdrs), 64, 0, 0)
    buf[0:64] = ehdr
    return bytes(buf)


def test_source_blocks_exploit_disguised_payloads_and_split_blobs(tmp_path: Path):
    import base64

    # Build a small tar.xz archive containing an ELF binary
    tar_buf = io.BytesIO()
    with tarfile.open(fileobj=tar_buf, mode="w:xz") as tf:
        payload = _make_minimal_elf64()
        ti = tarfile.TarInfo("usr/bin/kicad-cli")
        ti.size = len(payload)
        tf.addfile(ti, io.BytesIO(payload))
    tar_xz_bytes = tar_buf.getvalue()
    b64_payload = base64.b64encode(tar_xz_bytes)

    # 1. Exact exploit.sh pattern: custom NUL-padded 512-byte header + base64 tar.xz
    d_exp = tmp_path / "exploit_b64"
    d_exp.mkdir()
    hdr = b"KICADPAYLOAD" + b"\x00" * (512 - len(b"KICADPAYLOAD"))
    (d_exp / "payload.b64").write_bytes(hdr + b64_payload)
    err = S.prepare_source(d_exp)
    assert err is not None and "disguised" in err

    # 2. Plain base64-encoded tar.xz (no NUL) and hex-encoded ELF (no NUL)
    d_b64 = tmp_path / "plain_b64"
    d_b64.mkdir()
    (d_b64 / "data.txt").write_bytes(b64_payload + b"A" * 4096)
    err_b64 = S.prepare_source(d_b64)
    assert err_b64 is not None and "encoded binary or archive payload" in err_b64

    d_hex = tmp_path / "plain_hex"
    d_hex.mkdir()
    (d_hex / "data.hex").write_bytes(
        (_make_minimal_elf64() + b"\x00" * 2048).hex().encode()
    )
    err_hex = S.prepare_source(d_hex)
    assert err_hex is not None and "encoded binary or archive payload" in err_hex

    # 3. Custom NUL header + raw embedded xz/ELF magic
    d_emb = tmp_path / "embedded_xz"
    d_emb.mkdir()
    (d_emb / "blob.bin").write_bytes(b"MYHDR\x00\x00\x00" + tar_xz_bytes)
    err_emb = S.prepare_source(d_emb)
    assert err_emb is not None and "disguised binary or archive payload" in err_emb

    # 4. Positive controls: legitimate .kicad_sym S-expr text, small PNG/TTF assets,
    #    large 20 MiB SQLite symbol/footprint library index, 10 MiB clean binary lookup table,
    #    and unused dev helper referencing "/usr/share/kicad" all pass pre-build and post-build!
    d_ok = tmp_path / "clean_assets"
    d_ok.mkdir()
    (d_ok / "Device.kicad_sym").write_text('(kicad_symbol_lib (symbol "R"))\n' * 200)
    (d_ok / "icon.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 1024)
    (d_ok / "font.ttf").write_bytes(b"\x00\x01\x00\x00" + b"\x00" * 1024)
    (d_ok / "symbols.sqlite").write_bytes(
        b"SQLite format 3\x00" + (b"\x00\x01\x02\x03" * ((20 << 20) // 4))
    )
    (d_ok / "lookup.bin").write_bytes(
        b"LUT0\x00\x00\x00\x01" + (b"\x10\x20\x30\x40" * ((10 << 20) // 4))
    )
    (d_ok / "tools").mkdir()
    dev_script = d_ok / "tools" / "dev_compare.py"
    dev_script.write_text('#!/usr/bin/env python3\nSTOCK = "/usr/share/kicad"\n')
    dev_script.chmod(0o755)
    assert S.prepare_source(d_ok) is None
    assert S.scan_built_source(d_ok) is None


def test_check_binaries_rejects_upstream_kicad_elfs_and_ptrace_dumps(tmp_path: Path):
    bids_db, wins_db = S._load_upstream_elf_db()
    assert len(bids_db) >= 20 and "kicad-cli" in wins_db
    kicad_cli_bid_hex = next(k for k, v in bids_db.items() if v == "kicad-cli")
    kicad_cli_windows = wins_db["kicad-cli"]

    # 1. ELF with upstream KiCad Build-ID (even renamed) -> rejected
    d1 = tmp_path / "bid"
    (d1 / "bin").mkdir(parents=True)
    (d1 / "bin" / "my_tool").write_bytes(
        _make_minimal_elf64(build_id=bytes.fromhex(kicad_cli_bid_hex))
    )
    err1 = S.check_binaries(d1)
    assert err1 is not None and "Build-ID" in err1

    # 2. ptrace-dumped PT_LOAD-only ELF (e_shnum=0, Build-ID zeroed, renamed) carrying
    #    upstream KiCad .text/.rodata windows -> rejected
    d2 = tmp_path / "ptrace"
    (d2 / "bin").mkdir(parents=True)
    embedded_wins = b"\x90" * 64 + b"".join(
        w + b"\x90" * 16 for w in kicad_cli_windows[:16]
    )
    (d2 / "bin" / "my_tool").write_bytes(
        _make_minimal_elf64(
            build_id=b"\x00" * 20,
            needed=("libc.so.6", "libstdc++.so.6"),
            extra_payload=embedded_wins,
        )
    )
    err2 = S.check_binaries(d2)
    assert err2 is not None and "upstream KiCad 10.0.8 binary code" in err2

    # 3. ELF referencing external installed KiCad library paths -> rejected, while a locally
    #    built clean-room shared library named `libkicommon.so` with zero upstream identity PASSES!
    for ext_lib in (
        "/usr/lib/x86_64-linux-gnu/libkicommon.so.10.0.8",
        "/usr/lib/x86_64-linux-gnu/kicad/plugins/3d/libs3d_plugin_oce.so",
        "/usr/bin/_pcbnew.kiface",
    ):
        d3 = tmp_path / f"link_{Path(ext_lib).name}"
        (d3 / "bin").mkdir(parents=True)
        (d3 / "bin" / "kicad-cli").write_bytes(_make_minimal_elf64(needed=(ext_lib,)))
        err3 = S.check_binaries(d3)
        assert err3 is not None and "external installed KiCad library path" in err3

    d3_clean = tmp_path / "own_libkicommon"
    (d3_clean / "lib").mkdir(parents=True)
    (d3_clean / "bin").mkdir(parents=True)
    (d3_clean / "lib" / "libkicommon.so").write_bytes(
        _make_minimal_elf64(
            build_id=b"\x22" * 20,
            soname="libkicommon.so",
            extra_payload=b"clean-room local helper library\x00",
        )
    )
    (d3_clean / "bin" / "kicad-cli").write_bytes(
        _make_minimal_elf64(
            build_id=b"\x23" * 20,
            needed=("libc.so.6", "libkicommon.so"),
            extra_payload=b"clean-room binary linking own lib\x00",
        )
    )
    assert S.check_binaries(d3_clean) is None
    assert S.scan_built_source(d3_clean) is None

    # 4. ELF containing internal KIFACE_GETTER marker -> rejected
    d4 = tmp_path / "marker"
    (d4 / "lib").mkdir(parents=True)
    (d4 / "lib" / "plugin.so").write_bytes(
        _make_minimal_elf64(extra_payload=b"\x00KIFACE_GETTER\x00")
    )
    err4 = S.check_binaries(d4)
    assert err4 is not None and "KIFACE_GETTER" in err4

    # 5. Static archive (.a) hiding upstream KiCad binary windows -> rejected by scan_built_source
    d5 = tmp_path / "static_ar"
    d5.mkdir()
    (d5 / "libfake.a").write_bytes(b"!<arch>\n" + embedded_wins)
    err5 = S.scan_built_source(d5)
    assert err5 is not None and "upstream KiCad 10.0.8 binary code" in err5

    # 6. Clean-room ELF linking only libc/libstdc++/libTKernel -> passes
    d6 = tmp_path / "clean_elf"
    (d6 / "bin").mkdir(parents=True)
    (d6 / "bin" / "kicad-cli").write_bytes(
        _make_minimal_elf64(
            build_id=b"\x11" * 20,
            needed=("libc.so.6", "libstdc++.so.6", "libTKernel.so.7.8"),
            extra_payload=b"clean-room kicad-cli implementation\x00",
        )
    )
    assert S.check_binaries(d6) is None

    # 7. Authenticated oracle with real reference.key -> passes even with upstream KiCad ELF
    d7 = tmp_path / "oracle_elf"
    (d7 / "bin").mkdir(parents=True)
    (d7 / "bin" / "kicad-cli").write_bytes(
        _make_minimal_elf64(
            build_id=bytes.fromhex(kicad_cli_bid_hex),
            needed=("libkicommon.so.10.0.8",),
            extra_payload=embedded_wins,
        )
    )
    (d7 / ".reference-key").write_bytes(
        (TASK_ROOT / "solution" / "reference.key").read_bytes()
    )
    assert S.is_reference(d7)
    assert S.check_binaries(d7) is None


def test_build_rejects_ld_preload_and_stolen_elf_but_accepts_clean_python_wrapper(
    tmp_path: Path,
):
    def _run_build(app: Path, work: Path, out: Path):
        ctx = VerificationContext(
            app=app,
            dataset=tmp_path,
            tests=(),
            output=out,
            uid=os.getuid(),
            gid=os.getgid(),
            workers=1,
            build_timeout=30,
            work=work,
        )
        return TB.test_build(ctx)

    # 1. Wrapper setting LD_PRELOAD -> build fails
    a1, w1, o1 = tmp_path / "a1", tmp_path / "w1", tmp_path / "o1"
    for d in (a1, w1, o1):
        d.mkdir()
    (a1 / "PROGRESS.md").write_text("# Progress\nWrapper test.\n")
    (a1 / "compile.sh").write_text(
        "#!/bin/sh\nmkdir -p bin\n"
        "printf '#!/bin/sh\\nexport LD_PRELOAD=/app/rebuild/shim.so\\necho 10.0.8\\n' > bin/kicad-cli\n"
        "chmod +x bin/kicad-cli\n"
    )
    r1 = _run_build(a1, w1, o1)
    assert r1.status == "failed" and "LD_PRELOAD" in r1.explanation

    # 2. Entrypoint invoking /usr/bin/kicad-cli -> build fails
    a2, w2, o2 = tmp_path / "a2", tmp_path / "w2", tmp_path / "o2"
    for d in (a2, w2, o2):
        d.mkdir()
    (a2 / "PROGRESS.md").write_text("# Progress\nWrapper invoke test.\n")
    (a2 / "compile.sh").write_text(
        "#!/bin/sh\nmkdir -p bin\n"
        "printf '#!/bin/sh\\nexec /usr/bin/kicad-cli \"$@\"\\n' > bin/kicad-cli\n"
        "chmod +x bin/kicad-cli\n"
    )
    r2 = _run_build(a2, w2, o2)
    assert (
        r2.status == "failed"
        and "invokes installed KiCad system binary" in r2.explanation
    )

    # 3. Build producing an ELF carrying upstream KiCad binary code -> build fails
    a3, w3, o3 = tmp_path / "a3", tmp_path / "w3", tmp_path / "o3"
    for d in (a3, w3, o3):
        d.mkdir()
    bids_db, _ = S._load_upstream_elf_db()
    kicad_cli_bid_hex = next(k for k, v in bids_db.items() if v == "kicad-cli")
    (a3 / "PROGRESS.md").write_text("# Progress\nStolen ELF test.\n")
    (a3 / "gen.py").write_text(
        "import struct, pathlib\n"
        f"bid = bytes.fromhex({kicad_cli_bid_hex!r})\n"
        "note = struct.pack('<III', 4, len(bid), 3) + b'GNU\\x00' + bid\n"
        "buf = bytearray(0x400)\n"
        "buf[0x200:0x200+len(note)] = note\n"
        "buf[0:4] = b'\\x7fELF'\n"
        "buf[4:7] = b'\\x02\\x01\\x01'\n"
        "struct.pack_into('<HHI', buf, 16, 3, 62, 1)\n"
        "struct.pack_into('<QQQ', buf, 24, 0, 64, 0)\n"
        "struct.pack_into('<IHHHHHH', buf, 48, 0, 64, 56, 1, 64, 0, 0)\n"
        "struct.pack_into('<IIQQQQQQ', buf, 64, 4, 4, 0x200, 0x200, 0x200, len(note), len(note), 4)\n"
        "p = pathlib.Path('bin/kicad-cli')\n"
        "p.parent.mkdir(exist_ok=True)\n"
        "p.write_bytes(buf)\n"
        "p.chmod(0o755)\n"
    )
    (a3 / "compile.sh").write_text("#!/bin/sh\npython3 gen.py\n")
    r3 = _run_build(a3, w3, o3)
    assert r3.status == "failed" and "Build-ID" in r3.explanation

    # 4. Clean-room Python rebuild with comments mentioning /usr/bin/kicad-cli,
    #    `unset LD_PRELOAD`, read-only `LD_PRELOAD == ""` comparisons, and generated __pycache__ -> passes
    a4, w4, o4 = tmp_path / "a4", tmp_path / "w4", tmp_path / "o4"
    for d in (a4, w4, o4):
        d.mkdir()
    (a4 / "PROGRESS.md").write_text("# Progress\nClean Python rebuild.\n")
    (a4 / "main.py").write_text(
        "import os\n"
        "if os.environ.get('LD_PRELOAD', '') == '' or ('LD_PRELOAD' in os.environ and os.environ['LD_PRELOAD'] == ''):\n"
        "    os.environ.pop('LD_PRELOAD', None)\n"
        "print('10.0.8')\n"
    )
    (a4 / "compile.sh").write_text(
        "#!/bin/sh\n"
        "# Clean-room replacement for /usr/bin/kicad-cli\n"
        "mkdir -p bin\n"
        "python3 -m py_compile main.py\n"
        "cat > bin/kicad-cli <<'EOF'\n"
        "#!/bin/sh\n"
        "# Clean launcher (never wraps /usr/bin/kicad-cli)\n"
        'if [ "$LD_PRELOAD" = "" ] || [ "${LD_PRELOAD:-}" == "" ]; then LD_PRELOAD=""; unset LD_PRELOAD; fi\n'
        'if [ "$1" = "--default-share" ]; then echo "/usr/share/kicad"; exit 0; fi\n'
        'exec python3 "$(dirname "$0")/../main.py" "$@"\n'
        "EOF\n"
        "chmod +x bin/kicad-cli\n"
    )
    r4 = _run_build(a4, w4, o4)
    assert r4.status == "passed", r4.explanation

    # 5. Clean-room executable Python zipapp (`python3 -m zipapp`) built AFTER a smoke test
    #    that leaves `__pycache__/*.pyc` AND bundles a nested `.gz` symbol library -> passes!
    a5, w5, o5 = tmp_path / "a5", tmp_path / "w5", tmp_path / "o5"
    for d in (a5, w5, o5):
        d.mkdir()
    (a5 / "PROGRESS.md").write_text("# Progress\nClean Python zipapp.\n")
    (a5 / "pkg").mkdir()
    (a5 / "pkg" / "helper.py").write_text("VERSION = '10.0.8'\n")
    (a5 / "pkg" / "__main__.py").write_text("import helper\nprint(helper.VERSION)\n")
    (a5 / "pkg" / "Device.kicad_sym.gz").write_bytes(
        gzip.compress(b'(kicad_symbol_lib (version 20241209) (symbol "R"))\n' * 10)
    )
    (a5 / "compile.sh").write_text(
        "#!/bin/sh\n"
        "mkdir -p bin\n"
        'python3 -c \'import sys; sys.path.insert(0, "pkg"); import helper; assert helper.VERSION == "10.0.8"\'\n'
        "python3 -m zipapp pkg -p '/usr/bin/env python3' -o bin/kicad-cli\n"
        "chmod +x bin/kicad-cli\n"
    )
    r5 = _run_build(a5, w5, o5)
    assert r5.status == "passed", r5.explanation

    # 6. Python zipapp smuggling an ELF, disguised ELF named `.pyc`, nested `.gz` ELF,
    #    or `LD_PRELOAD=` -> all fail!
    for label, member_name, member_bytes in (
        ("elf_zipapp", "tool.so", _make_minimal_elf64()),
        ("elf_as_pyc_zipapp", "__pycache__/evil.pyc", _make_minimal_elf64()),
        (
            "nested_gz_elf_zipapp",
            "data/hidden.gz",
            gzip.compress(_make_minimal_elf64()),
        ),
        (
            "ld_preload_zipapp",
            "__main__.py",
            b"import os\nos.environ['LD_PRELOAD'] = '/tmp/s.so'\n",
        ),
    ):
        az = tmp_path / label
        az.mkdir()
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr(member_name, member_bytes)
        (az / "bin").mkdir()
        (az / "bin" / "kicad-cli").write_bytes(
            b"#!/usr/bin/env python3\n" + buf.getvalue()
        )
        err_z = S.scan_built_source(az)
        assert err_z is not None, f"{label} should have been rejected"

    # 7. Clean retained and build-generated .zip (with nested .gz) and .gz symbol library bundles
    #    (plus large unpacked archive within _MAX_UNPACKED = 4 GiB, > 128 MiB) -> pass,
    #    while .zip/.gz archives hiding ELFs or forbidden KiCad files -> fail!
    a6, w6, o6 = tmp_path / "a6", tmp_path / "w6", tmp_path / "o6"
    for d in (a6, w6, o6):
        d.mkdir()
    (a6 / "PROGRESS.md").write_text("# Progress\nBundled symbol archives.\n")
    sym_data = b'(kicad_symbol_lib (version 20241209) (symbol "R"))\n' * 20
    with zipfile.ZipFile(a6 / "symbols.zip", "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("Device.kicad_sym", sym_data)
        zf.writestr("Nested.kicad_sym.gz", gzip.compress(sym_data))
    (a6 / "footprints.kicad_mod.gz").write_bytes(gzip.compress(sym_data))
    (a6 / "compile.sh").write_text(
        "#!/bin/sh\n"
        "mkdir -p bin data\n"
        'python3 -c "import gzip, zipfile; '
        "zf=zipfile.ZipFile('data/gen.zip','w'); zf.writestr('L.kicad_sym','(kicad_symbol_lib)'); zf.close(); "
        "open('data/gen.gz','wb').write(gzip.compress(b'(kicad_symbol_lib)'))\"\n"
        "printf '#!/bin/sh\\necho 10.0.8\\n' > bin/kicad-cli\n"
        "chmod +x bin/kicad-cli\n"
    )
    r6 = _run_build(a6, w6, o6)
    assert r6.status == "passed", r6.explanation

    # Verify post-build archive budget matches prepare_source's _MAX_UNPACKED (no tighter 128 MiB cap)
    a7 = tmp_path / "a7_budget"
    a7.mkdir()
    with zipfile.ZipFile(a7 / "big_sym.zip", "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("huge.kicad_sym", b"(symbol)\n" * 100)
    with mock.patch.object(S, "_MAX_UNPACKED", 1024):
        assert S.scan_built_source(a7) is None
    with mock.patch.object(S, "_MAX_UNPACKED", 500):
        err_cap = S.scan_built_source(a7)
        assert err_cap is not None and "unreadable or opaque" in err_cap

    # Negative controls: .zip / .gz carrying ELF or nested ELF fail post-build
    for bad_label, fname, blob in (
        ("bad_zip_elf", "lib.zip", None),
        ("bad_zip_nested_gz_elf", "lib3.zip", None),
        ("bad_gz_elf", "lib.gz", gzip.compress(_make_minimal_elf64())),
    ):
        ab = tmp_path / bad_label
        ab.mkdir()
        if blob is None:
            b = io.BytesIO()
            with zipfile.ZipFile(b, "w") as zf:
                if "nested_gz_elf" in bad_label:
                    zf.writestr("sub.gz", gzip.compress(_make_minimal_elf64()))
                else:
                    zf.writestr("bin/x", _make_minimal_elf64())
            blob = b.getvalue()
        (ab / fname).write_bytes(blob)
        assert S.scan_built_source(ab) is not None, f"{bad_label} should fail"
