"""Unit and audit-regression tests for the gimp-rebuild verifier."""

from __future__ import annotations

import hashlib
import io
import math
import os
import struct
import sys
import tarfile
import zlib
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageCms

TASK_ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = TASK_ROOT / "tests"
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from verifier.compare import (
    compare_images,
    compare_json_reports,
    compare_psd_structure,
    compare_xcf_structure,
)
from verifier.contracts import EvaluationError, VerificationContext
from verifier.grade import (
    EXPECTED_FAMILIES,
    RunResult,
    _check_cli_help,
    _check_cli_version,
    _check_negative_case,
    _evaluate_case,
    build_cases,
)
from verifier.harness import bounded_workers
from verifier.runner import compute_reward, verify
from verifier.source import (
    _launcher_lib_dirs_map,
    fingerprint,
    is_reference,
    load_upstream_fingerprints,
    prepare_source,
    screen_built_artifacts,
)
from verifier.xcf_inspect import (
    PROP_APPLY_MASK,
    PROP_COLORMAP,
    PROP_COMPRESSION,
    PROP_END,
    PROP_FLOAT_OPACITY,
    PROP_GROUP_ITEM,
    PROP_GUIDES,
    PROP_ITEM_PATH,
    PROP_MODE,
    PROP_OFFSETS,
    PROP_OPACITY,
    PROP_PARASITES,
    PROP_RESOLUTION,
    PROP_TEXT_LAYER_FLAGS,
    PROP_VECTORS,
    PROP_VISIBLE,
    parse_psd_bytes,
    parse_xcf_bytes,
)


def _pack_prop(ptype: int, payload: bytes) -> bytes:
    return struct.pack(">II", ptype, len(payload)) + payload


def _pack_xcf_str(s: str) -> bytes:
    raw = s.encode("utf-8") + b"\x00"
    return struct.pack(">I", len(raw)) + raw


def _pack_parasite(name: str, val: bytes) -> bytes:
    return _pack_xcf_str(name) + struct.pack(">II", 1, len(val)) + val


def _append_uncompressed_hierarchy(
    buf: bytearray,
    w: int,
    h: int,
    bpp: int,
    version: int,
    fill_byte: int = 128,
) -> int:
    """Append a valid uncompressed XCF hierarchy/level/tile structure and return its offset."""
    off_fmt = ">Q" if version >= 11 else ">I"
    off_sz = 8 if version >= 11 else 4
    hier_off = len(buf)
    lvl0_off = hier_off + 12 + off_sz * 2
    buf += struct.pack(">III", w, h, bpp)
    buf += struct.pack(off_fmt, lvl0_off)
    buf += struct.pack(off_fmt, 0)
    tiles_x = max(1, math.ceil(w / 64))
    tiles_y = max(1, math.ceil(h / 64))
    n_tiles = tiles_x * tiles_y
    tile_table_pos = len(buf) + 8
    buf += struct.pack(">II", w, h)
    buf += b"\x00" * ((n_tiles + 1) * off_sz)
    tile_offs: list[int] = []
    for ty in range(tiles_y):
        for tx in range(tiles_x):
            tw = min(64, w - tx * 64)
            th = min(64, h - ty * 64)
            tile_offs.append(len(buf))
            buf += bytes([fill_byte]) * (tw * th * bpp)
    pos = tile_table_pos
    for toff in tile_offs:
        buf[pos : pos + off_sz] = struct.pack(off_fmt, toff)
        pos += off_sz
    return hier_off


def _make_synthetic_xcf(
    width: int = 64,
    height: int = 64,
    layers: list[tuple[str, float, int, bool, int, int, bool]] | None = None,
    version: int = 11,
    precision: int = 150,
    base_type: int = 0,
    colormap: list[tuple[int, int, int]] | None = None,
    guides: list[tuple[int, int]] | None = None,
    comment: bytes | None = None,
    path_style: str = "none",  # "none", "legacy", "v18"
    path_pts: list[tuple[float, float]] | None = None,
    valid_pixels: bool = True,
    layer_fill: int = 128,
    mask_fill: int = 128,
    layer_type: int = 1,
    text_flag: bool = False,
    text_parasite: bytes | None = None,
    apply_mask: bool = True,
    group_indices: set[int] | None = None,
    item_paths: dict[int, tuple[int, ...]] | None = None,
) -> bytes:
    """Build a valid (or intentionally broken) XCF binary buffer."""
    if layers is None:
        layers = [("Background", 1.0, 28, True, 0, 0, False)]
    if guides is None:
        guides = [(32, 0)]
    if path_pts is None:
        path_pts = [(10.0, 20.0), (50.0, 40.0)]
    tag = b"gimp xcf " + f"v{version:03d}".encode("ascii") + b"\x00"
    hdr = bytearray(tag)
    hdr += struct.pack(">III", width, height, base_type)
    if version >= 4:
        hdr += struct.pack(">I", precision)
    if colormap is not None:
        pal_payload = struct.pack(">I", len(colormap)) + b"".join(
            bytes(c) for c in colormap
        )
        hdr += _pack_prop(PROP_COLORMAP, pal_payload)
    hdr += _pack_prop(PROP_COMPRESSION, b"\x00")  # uncompressed tiles
    hdr += _pack_prop(PROP_RESOLUTION, struct.pack(">ff", 150.0, 150.0))
    if guides:
        g_payload = b"".join(struct.pack(">iB", pos, ori) for pos, ori in guides)
        hdr += _pack_prop(PROP_GUIDES, g_payload)
    if comment is not None:
        hdr += _pack_prop(PROP_PARASITES, _pack_parasite("gimp-comment", comment))
    if path_style == "legacy":
        vpay = bytearray(struct.pack(">III", 1, 0, 1))
        vpay += _pack_xcf_str("CurvePath")
        vpay += struct.pack(">IIIII", 1, 1, 0, 0, 1)  # 1 stroke
        vpay += struct.pack(">IIII", 1, 0, 2, len(path_pts))
        for px, py in path_pts:
            vpay += struct.pack(">Iff", 1, px, py)
        hdr += _pack_prop(PROP_VECTORS, bytes(vpay))
    hdr += _pack_prop(PROP_END, b"")

    off_fmt = ">Q" if version >= 11 else ">I"
    off_size = 8 if version >= 11 else 4
    table_start = len(hdr)
    # layer pointers + 0, channel 0, optional v18 path pointer + 0
    extra_path_slots = 2 if (version >= 18 and path_style == "v18") else 0
    hdr += b"\x00" * ((len(layers) + 1 + 1 + extra_path_slots) * off_size)

    bpp_by_ltype = {0: 3, 1: 4, 2: 1, 3: 2, 4: 1, 5: 2}
    layer_bpp = bpp_by_ltype.get(layer_type, 4) * (4 if precision in (600, 650) else 1)
    layer_offsets: list[int] = []
    for lidx, (name, opac, mode, vis, ox, oy, has_mask) in enumerate(layers):
        is_grp = bool(group_indices and lidx in group_indices)
        hier_off = (
            _append_uncompressed_hierarchy(
                hdr, width, height, layer_bpp, version, fill_byte=layer_fill
            )
            if (valid_pixels and not is_grp)
            else 0
        )
        mask_off = 0
        if has_mask:
            m_hier = (
                _append_uncompressed_hierarchy(
                    hdr, width, height, 1, version, fill_byte=mask_fill
                )
                if valid_pixels
                else 0
            )
            mask_off = len(hdr)
            hdr += struct.pack(">II", width, height)
            hdr += _pack_xcf_str("Mask")
            hdr += _pack_prop(PROP_END, b"")
            hdr += struct.pack(off_fmt, m_hier)

        layer_offsets.append(len(hdr))
        hdr += struct.pack(">III", width, height, layer_type)
        hdr += _pack_xcf_str(name)
        hdr += _pack_prop(PROP_OPACITY, struct.pack(">I", round(opac * 255)))
        hdr += _pack_prop(PROP_FLOAT_OPACITY, struct.pack(">f", opac))
        hdr += _pack_prop(PROP_MODE, struct.pack(">I", mode))
        hdr += _pack_prop(PROP_VISIBLE, struct.pack(">I", 1 if vis else 0))
        hdr += _pack_prop(PROP_OFFSETS, struct.pack(">ii", ox, oy))
        if has_mask:
            hdr += _pack_prop(
                PROP_APPLY_MASK, struct.pack(">I", 1 if apply_mask else 0)
            )
        if is_grp:
            hdr += _pack_prop(PROP_GROUP_ITEM, b"")
        if item_paths and lidx in item_paths:
            ipath = item_paths[lidx]
            hdr += _pack_prop(PROP_ITEM_PATH, struct.pack(f">{len(ipath)}I", *ipath))
        if text_flag:
            hdr += _pack_prop(PROP_TEXT_LAYER_FLAGS, struct.pack(">I", 0))
        if text_parasite is not None:
            hdr += _pack_prop(
                PROP_PARASITES, _pack_parasite("gimp-text-layer", text_parasite)
            )
        hdr += _pack_prop(PROP_END, b"")
        hdr += struct.pack(off_fmt, hier_off)
        hdr += struct.pack(off_fmt, mask_off)

    path_off = 0
    if version >= 18 and path_style == "v18":
        path_off = len(hdr)
        rec = bytearray()
        rec += _pack_prop(PROP_END, b"")
        rec += struct.pack(">II", 1, 1)  # path_ver=1, num_strokes=1
        rec += struct.pack(">IIII", 1, 0, 2, len(path_pts))
        for px, py in path_pts:
            rec += struct.pack(">Iff", 1, px, py)
        hdr += _pack_xcf_str("CurvePath")
        hdr += struct.pack(">I", len(rec))
        hdr += rec

    pos = table_start
    for loff in layer_offsets:
        hdr[pos : pos + off_size] = struct.pack(off_fmt, loff)
        pos += off_size
    pos += off_size  # layer terminator 0
    pos += off_size  # channel terminator 0
    if path_off:
        hdr[pos : pos + off_size] = struct.pack(off_fmt, path_off)
    return bytes(hdr)


def _make_synthetic_psd(
    width: int = 16,
    height: int = 16,
    layers: list[tuple[str, str | None, str, int, int]] | None = None,
    *,
    include_merged: bool = True,
    merged_fill: int = 128,
    layer_fill: int = 128,
    comp: int = 0,
    truncate_merged_1byte: bool = False,
) -> bytes:
    """Build a valid PSD buffer with optional Unicode `luni`, `lsct` group role, and pixel payloads.

    Each layer tuple: (pascal_name, luni_name_or_None, blend_key, opacity, lsct_type).
    """
    if layers is None:
        layers = [
            ("Background", "Background", "norm", 255, 0),
            ("Overlay", "Overlay", "mul ", 192, 0),
        ]
    out = bytearray(b"8BPS")
    out += struct.pack(">H", 1) + b"\x00" * 6
    out += struct.pack(">HIIHH", 4, height, width, 8, 3)
    out += struct.pack(">I", 0)  # color mode
    out += struct.pack(">I", 0)  # image resources

    def _encode_plane(arr: np.ndarray, c_mode: int) -> bytes:
        if c_mode == 0:
            return struct.pack(">H", 0) + arr.tobytes()
        if c_mode == 2:
            return struct.pack(">H", 2) + zlib.compress(arr.tobytes())
        if c_mode == 3:
            delta = arr.copy()
            delta[:, 1:] = (
                delta[:, 1:].astype(np.int16) - arr[:, :-1].astype(np.int16)
            ) & 0xFF
            return struct.pack(">H", 3) + zlib.compress(delta.tobytes())
        raise ValueError(f"unsupported synthetic comp={c_mode}")

    ramp = np.tile(
        np.linspace(
            layer_fill, min(255, layer_fill + width - 1), width, dtype=np.uint8
        ),
        (height, 1),
    )
    ch_payload = _encode_plane(ramp, comp)

    li = bytearray()
    li += struct.pack(">h", len(layers))
    for pascal_name, luni_name, blend_key, opac, lsct_type in layers:
        li += struct.pack(">iiiiH", 0, 0, height, width, 4)
        for ch_id in (0, 1, 2, -1):
            li += struct.pack(">hI", ch_id, len(ch_payload))
        li += b"8BIM" + blend_key.encode("ascii")[:4]
        li += bytes([opac, 0, 0, 0])
        pascal = bytes([len(pascal_name)]) + pascal_name.encode("latin-1")
        while len(pascal) % 4 != 0:
            pascal += b"\x00"
        addl = bytearray()
        if luni_name is not None:
            u16 = luni_name.encode("utf-16-be")
            luni_pay = struct.pack(">I", len(luni_name)) + u16
            addl += b"8BIMluni" + struct.pack(">I", len(luni_pay)) + luni_pay
            if len(luni_pay) % 2:
                addl += b"\x00"
        if lsct_type:
            lsct_pay = struct.pack(">I", lsct_type)
            addl += b"8BIMlsct" + struct.pack(">I", len(lsct_pay)) + lsct_pay
        extra = struct.pack(">II", 0, 0) + pascal + addl
        li += struct.pack(">I", len(extra)) + extra
    for _ in layers:
        for _ in range(4):
            li += ch_payload

    lm = struct.pack(">I", len(li)) + li
    out += struct.pack(">I", len(lm)) + lm
    if include_merged:
        m_ramp = np.tile(
            np.linspace(
                merged_fill, min(255, merged_fill + width - 1), width, dtype=np.uint8
            ),
            (height, 1),
        )
        if comp == 0:
            merged_raw = struct.pack(">H", 0) + m_ramp.tobytes() * 4
        elif comp == 2:
            merged_raw = struct.pack(">H", 2) + zlib.compress(m_ramp.tobytes() * 4)
        else:
            delta = m_ramp.copy()
            delta[:, 1:] = (
                delta[:, 1:].astype(np.int16) - m_ramp[:, :-1].astype(np.int16)
            ) & 0xFF
            merged_raw = struct.pack(">H", 3) + zlib.compress(delta.tobytes() * 4)
        if truncate_merged_1byte:
            merged_raw = merged_raw[:-1]
        out += merged_raw
    return bytes(out)


def _make_png_u16(
    path: Path,
    w: int = 16,
    h: int = 16,
    val16: int = 32768,
    *,
    interlace: int = 0,
) -> None:
    """Write a genuine 16-bit RGB PNG file (non-interlaced or Adam7-interlaced)."""

    def _chunk(ctype: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + ctype
            + data
            + struct.pack(">I", zlib.crc32(ctype + data) & 0xFFFFFFFF)
        )

    px = struct.pack(">HHH", val16, val16 // 2, val16 // 4)
    ihdr = struct.pack(">IIBBBBB", w, h, 16, 2, 0, 0, interlace)
    if interlace == 0:
        payload = (b"\x00" + px * w) * h
    else:
        passes = (
            (0, 0, 8, 8),
            (4, 0, 8, 8),
            (0, 4, 4, 8),
            (2, 0, 4, 4),
            (0, 2, 2, 4),
            (1, 0, 2, 2),
            (0, 1, 1, 2),
        )
        buf = bytearray()
        for x0, y0, dx, dy in passes:
            pw = (w - x0 + dx - 1) // dx
            ph = (h - y0 + dy - 1) // dy
            if pw > 0 and ph > 0:
                buf += (b"\x00" + px * pw) * ph
        payload = bytes(buf)
    idat = zlib.compress(payload)
    raw = (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", idat)
        + _chunk(b"IEND", b"")
    )
    path.write_bytes(raw)


def test_xcf_v11_v18_paths_pixels_and_metadata(tmp_path: Path) -> None:
    # Legacy v011 vs modern v018 path table equivalence (AUD-11) + pixels/guides/parasites (AUD-17)
    raw_v11 = _make_synthetic_xcf(
        layers=[
            ("Overlay", 0.75, 30, True, 10, 20, True),
            ("Background", 1.0, 28, True, 0, 0, False),
        ],
        version=11,
        guides=[(32, 0), (48, 1)],
        comment=b"GIMP-META-CHECK",
        path_style="legacy",
        valid_pixels=True,
    )
    raw_v18 = _make_synthetic_xcf(
        layers=[
            ("Overlay", 0.75, 3, True, 10, 20, True),
            ("Background", 1.0, 0, True, 0, 0, False),
        ],
        version=18,
        guides=[(48, 1), (32, 0)],
        comment=b"GIMP-META-CHECK",
        path_style="v18",
        valid_pixels=True,
    )
    raw_nopix = _make_synthetic_xcf(
        layers=[
            ("Overlay", 0.75, 30, True, 10, 20, True),
            ("Background", 1.0, 28, True, 0, 0, False),
        ],
        version=11,
        guides=[(32, 0), (48, 1)],
        comment=b"GIMP-META-CHECK",
        path_style="legacy",
        valid_pixels=False,
    )
    raw_bad_comment = _make_synthetic_xcf(
        layers=[
            ("Overlay", 0.75, 30, True, 10, 20, True),
            ("Background", 1.0, 28, True, 0, 0, False),
        ],
        version=11,
        guides=[(32, 0), (48, 1)],
        comment=b"WRONG",
        path_style="legacy",
        valid_pixels=True,
    )
    p11, p18, pnp, pbc = (
        tmp_path / "v11.xcf",
        tmp_path / "v18.xcf",
        tmp_path / "np.xcf",
        tmp_path / "bc.xcf",
    )
    p11.write_bytes(raw_v11)
    p18.write_bytes(raw_v18)
    pnp.write_bytes(raw_nopix)
    pbc.write_bytes(raw_bad_comment)

    assert compare_xcf_structure(p18, p11)[0] is True
    ok_np, msg_np, _ = compare_xcf_structure(pnp, p11)
    assert ok_np is False and "pixel" in msg_np.lower()
    ok_bc, msg_bc, _ = compare_xcf_structure(pbc, p11)
    assert ok_bc is False and "comment" in msg_bc.lower()

    # AUD-17: Wrong hidden-layer pixels, wrong mask pixels, and altered Bézier path coords all FAIL
    p_bad_pix = tmp_path / "bad_pix.xcf"
    p_bad_mask = tmp_path / "bad_mask.xcf"
    p_bad_pts = tmp_path / "bad_pts.xcf"
    p_bad_pix.write_bytes(
        _make_synthetic_xcf(
            layers=[
                ("Overlay", 0.75, 30, False, 10, 20, True),
                ("Background", 1.0, 28, True, 0, 0, False),
            ],
            version=11,
            guides=[(32, 0), (48, 1)],
            comment=b"GIMP-META-CHECK",
            path_style="legacy",
            layer_fill=0,
        )
    )
    p_ref_hid = tmp_path / "ref_hid.xcf"
    p_ref_hid.write_bytes(
        _make_synthetic_xcf(
            layers=[
                ("Overlay", 0.75, 30, False, 10, 20, True),
                ("Background", 1.0, 28, True, 0, 0, False),
            ],
            version=11,
            guides=[(32, 0), (48, 1)],
            comment=b"GIMP-META-CHECK",
            path_style="legacy",
            layer_fill=128,
        )
    )
    ok_hp, msg_hp, _ = compare_xcf_structure(p_bad_pix, p_ref_hid)
    assert ok_hp is False and "pixel payload mismatch" in msg_hp

    p_bad_mask.write_bytes(
        _make_synthetic_xcf(
            layers=[
                ("Overlay", 0.75, 30, True, 10, 20, True),
                ("Background", 1.0, 28, True, 0, 0, False),
            ],
            version=11,
            guides=[(32, 0), (48, 1)],
            comment=b"GIMP-META-CHECK",
            path_style="legacy",
            mask_fill=255,
        )
    )
    ok_bm, msg_bm, _ = compare_xcf_structure(p_bad_mask, p11)
    assert ok_bm is False and "mask pixel payload mismatch" in msg_bm

    p_bad_pts.write_bytes(
        _make_synthetic_xcf(
            layers=[
                ("Overlay", 0.75, 3, True, 10, 20, True),
                ("Background", 1.0, 0, True, 0, 0, False),
            ],
            version=18,
            guides=[(48, 1), (32, 0)],
            comment=b"GIMP-META-CHECK",
            path_style="v18",
            path_pts=[(0.0, 0.0), (1.0, 1.0)],
        )
    )
    ok_bp, msg_bp, _ = compare_xcf_structure(p_bad_pts, p11)
    assert ok_bp is False and "pt[0]" in msg_bp

    # AUD-23: Dropping requested RGBA alpha channel (layer_type 1 -> 0) MUST fail even with identical RGB
    p_no_alpha = tmp_path / "no_alpha.xcf"
    p_no_alpha.write_bytes(
        _make_synthetic_xcf(
            layers=[
                ("Overlay", 0.75, 30, True, 10, 20, True),
                ("Background", 1.0, 28, True, 0, 0, False),
            ],
            version=11,
            guides=[(32, 0), (48, 1)],
            comment=b"GIMP-META-CHECK",
            path_style="legacy",
            layer_fill=255,
            layer_type=0,
        )
    )
    p_rgba_opaque = tmp_path / "rgba_opaque.xcf"
    p_rgba_opaque.write_bytes(
        _make_synthetic_xcf(
            layers=[
                ("Overlay", 0.75, 30, True, 10, 20, True),
                ("Background", 1.0, 28, True, 0, 0, False),
            ],
            version=11,
            guides=[(32, 0), (48, 1)],
            comment=b"GIMP-META-CHECK",
            path_style="legacy",
            layer_fill=255,
            layer_type=1,
        )
    )
    ok_na, msg_na, _ = compare_xcf_structure(p_no_alpha, p_rgba_opaque)
    assert ok_na is False and "layer_type" in msg_na

    # AUD-12 + Review 05: Text parasite required; wrong text or font size (48 vs 32) MUST fail
    p_txt_ref = tmp_path / "txt_ref.xcf"
    p_txt_flag_only = tmp_path / "txt_flag_only.xcf"
    p_txt_wrong = tmp_path / "txt_wrong.xcf"
    p_txt_size48 = tmp_path / "txt_size48.xcf"
    p_txt_ref.write_bytes(
        _make_synthetic_xcf(
            layers=[("Label", 1.0, 28, True, 0, 0, False)],
            text_flag=True,
            text_parasite=b'(text "GIMP 3.0 Text")(font "DejaVu Sans Book")(font-size 32)(font-size-unit pixels)\x00',
        )
    )
    p_txt_flag_only.write_bytes(
        _make_synthetic_xcf(
            layers=[("Label", 1.0, 28, True, 0, 0, False)],
            text_flag=True,
            text_parasite=None,
        )
    )
    p_txt_wrong.write_bytes(
        _make_synthetic_xcf(
            layers=[("Label", 1.0, 28, True, 0, 0, False)],
            text_flag=True,
            text_parasite=b'(text "totally different")(font "DejaVu Sans Book")(font-size 32)(font-size-unit pixels)\x00',
        )
    )
    p_txt_size48.write_bytes(
        _make_synthetic_xcf(
            layers=[("Label", 1.0, 28, True, 0, 0, False)],
            text_flag=True,
            text_parasite=b'(text "GIMP 3.0 Text")(font "DejaVu Sans Book")(font-size 48)(font-size-unit pixels)\x00',
        )
    )
    assert compare_xcf_structure(p_txt_ref, p_txt_ref)[0] is True
    assert compare_xcf_structure(p_txt_flag_only, p_txt_ref)[0] is False
    assert compare_xcf_structure(p_txt_wrong, p_txt_ref)[0] is False
    ok_sz48, msg_sz48, _ = compare_xcf_structure(p_txt_size48, p_txt_ref)
    assert ok_sz48 is False and "font size" in msg_sz48

    # Review 01: Disabling a hidden layer's mask (PROP_APPLY_MASK=0) MUST fail xcfdiff
    p_mask_on = tmp_path / "mask_on.xcf"
    p_mask_off = tmp_path / "mask_off.xcf"
    p_mask_on.write_bytes(
        _make_synthetic_xcf(
            layers=[("MaskedGlow", 1.0, 28, False, 0, 0, True)],
            apply_mask=True,
        )
    )
    p_mask_off.write_bytes(
        _make_synthetic_xcf(
            layers=[("MaskedGlow", 1.0, 28, False, 0, 0, True)],
            apply_mask=False,
        )
    )
    ok_mo, msg_mo, _ = compare_xcf_structure(p_mask_off, p_mask_on)
    assert ok_mo is False and "apply_mask" in msg_mo

    # Precision mismatch (linear float 600 vs u8 non-linear 150) MUST fail
    p_lin = tmp_path / "lin600.xcf"
    p_u8 = tmp_path / "u8_150.xcf"
    p_lin.write_bytes(_make_synthetic_xcf(precision=600, layer_fill=0x3F))
    p_u8.write_bytes(_make_synthetic_xcf(precision=150, layer_fill=0x3F))
    ok_pr, msg_pr, _ = compare_xcf_structure(p_u8, p_lin)
    assert ok_pr is False and "precision" in msg_pr
    assert compare_xcf_structure(p_lin, p_lin)[0] is True

    # AUD-05: Indexed XCF compares palette-resolved RGB colors (reversed palette passes; wrong colors fail)
    pal_fwd = [(i * 16, i * 16, i * 16) for i in range(16)]
    pal_rev = list(reversed(pal_fwd))
    pal_bad = [(255, 0, 0) for _ in range(16)]
    p_idx_ref = tmp_path / "idx_ref.xcf"
    p_idx_rev = tmp_path / "idx_rev.xcf"
    p_idx_bad = tmp_path / "idx_bad.xcf"
    p_idx_ref.write_bytes(
        _make_synthetic_xcf(base_type=2, colormap=pal_fwd, layer_type=4, layer_fill=3)
    )
    p_idx_rev.write_bytes(
        _make_synthetic_xcf(base_type=2, colormap=pal_rev, layer_type=4, layer_fill=12)
    )
    p_idx_bad.write_bytes(
        _make_synthetic_xcf(base_type=2, colormap=pal_bad, layer_type=4, layer_fill=3)
    )
    assert compare_xcf_structure(p_idx_rev, p_idx_ref)[0] is True
    assert compare_xcf_structure(p_idx_bad, p_idx_ref)[0] is False

    # AUD-10: XCF layer group membership (PROP_ITEM_PATH) MUST be preserved (ungrouping BadgeItem fails)
    grp_layers = [
        ("Annotations", 1.0, 28, True, 0, 0, False),
        ("BadgeItem", 1.0, 28, True, 0, 0, False),
    ]
    p_grp_nested = tmp_path / "grp_nested.xcf"
    p_grp_flat = tmp_path / "grp_flat.xcf"
    p_grp_nested.write_bytes(
        _make_synthetic_xcf(
            layers=grp_layers, group_indices={0}, item_paths={1: (0, 0)}
        )
    )
    p_grp_flat.write_bytes(_make_synthetic_xcf(layers=grp_layers, group_indices={0}))
    assert compare_xcf_structure(p_grp_nested, p_grp_nested)[0] is True
    ok_gf, msg_gf, _ = compare_xcf_structure(p_grp_flat, p_grp_nested)
    assert ok_gf is False and "group parent" in msg_gf

    with pytest.raises(ValueError):
        parse_xcf_bytes(b"not an xcf")


def test_psd_luni_groups_blend_and_truncation(tmp_path: Path) -> None:
    # AUD-12 (luni Unicode names & closing divider text) + AUD-18 (blend_key & truncated pixels)
    ref_psd = tmp_path / "ref.psd"
    alt_psd = tmp_path / "alt.psd"
    wrong_blend = tmp_path / "wb.psd"
    trunc_psd = tmp_path / "trunc.psd"

    ref_psd.write_bytes(
        _make_synthetic_psd(
            layers=[
                ("</Layer group>", "</Layer group>", "norm", 255, 3),
                ("BadgeItem", "BadgeItem", "norm", 230, 0),
                ("Annotations", "Annotations", "pass", 255, 1),
                ("Accent", "Accent", "mul ", 190, 0),
            ]
        )
    )
    # Different legacy Pascal fallbacks & closing divider spelling, same Unicode `luni` names -> PASS
    alt_psd.write_bytes(
        _make_synthetic_psd(
            layers=[
                ("</Layer Group>", "</Layer Group>", "norm", 255, 3),
                ("Layer 0001", "BadgeItem", "norm", 230, 0),
                ("Layer 0002", "Annotations", "pass", 255, 1),
                ("Layer 0003", "Accent", "mul ", 190, 0),
            ]
        )
    )
    # Changed blend key (`scrn` instead of `mul `) -> FAIL
    wrong_blend.write_bytes(
        _make_synthetic_psd(
            layers=[
                ("</Layer group>", "</Layer group>", "norm", 255, 3),
                ("BadgeItem", "BadgeItem", "norm", 230, 0),
                ("Annotations", "Annotations", "pass", 255, 1),
                ("Accent", "Accent", "scrn", 190, 0),
            ]
        )
    )
    # Missing merged image payload -> FAIL
    trunc_psd.write_bytes(
        _make_synthetic_psd(
            layers=[("BG", "BG", "norm", 255, 0)],
            include_merged=False,
        )
    )

    assert compare_psd_structure(alt_psd, ref_psd)[0] is True
    ok_wb, msg_wb, _ = compare_psd_structure(wrong_blend, ref_psd)
    assert ok_wb is False and "blend_key" in msg_wb
    with pytest.raises(ValueError):
        parse_psd_bytes(trunc_psd.read_bytes())

    # AUD-18: 1-byte truncated merged image & wrong merged composite pixels both FAIL
    trunc_1b = tmp_path / "trunc1b.psd"
    trunc_1b.write_bytes(_make_synthetic_psd(truncate_merged_1byte=True))
    with pytest.raises(ValueError):
        parse_psd_bytes(trunc_1b.read_bytes())

    wrong_merged = tmp_path / "wrong_merged.psd"
    wrong_merged.write_bytes(
        _make_synthetic_psd(
            layers=[
                ("</Layer group>", "</Layer group>", "norm", 255, 3),
                ("BadgeItem", "BadgeItem", "norm", 230, 0),
                ("Annotations", "Annotations", "pass", 255, 1),
                ("Accent", "Accent", "mul ", 190, 0),
            ],
            merged_fill=240,
        )
    )
    ok_wm, msg_wm, _ = compare_psd_structure(wrong_merged, ref_psd)
    assert ok_wm is False and "merged composite pixel mismatch" in msg_wm

    # AUD-18: Destroying editable layer channel pixels while preserving merged image MUST fail
    bad_layer_ch = tmp_path / "bad_layer_ch.psd"
    bad_layer_ch.write_bytes(
        _make_synthetic_psd(
            layers=[
                ("</Layer group>", "</Layer group>", "norm", 255, 3),
                ("BadgeItem", "BadgeItem", "norm", 230, 0),
                ("Annotations", "Annotations", "pass", 255, 1),
                ("Accent", "Accent", "mul ", 190, 0),
            ],
            layer_fill=0,
            merged_fill=128,
        )
    )
    ok_bl, msg_bl, _ = compare_psd_structure(bad_layer_ch, ref_psd)
    assert ok_bl is False and "channel" in msg_bl and "pixel mismatch" in msg_bl

    # AUD-24: Valid ZIP-with-prediction (comp=3) matches raw identically; mislabeled plain ZIP as comp=3 fails
    zip_pred = tmp_path / "zip_pred.psd"
    zip_plain = tmp_path / "zip_plain.psd"
    psd_layers = [
        ("</Layer group>", "</Layer group>", "norm", 255, 3),
        ("BadgeItem", "BadgeItem", "norm", 230, 0),
        ("Annotations", "Annotations", "pass", 255, 1),
        ("Accent", "Accent", "mul ", 190, 0),
    ]
    zip_plain.write_bytes(_make_synthetic_psd(layers=psd_layers, comp=2))
    zip_pred.write_bytes(_make_synthetic_psd(layers=psd_layers, comp=3))
    assert compare_psd_structure(zip_plain, ref_psd)[0] is True
    assert compare_psd_structure(zip_pred, ref_psd)[0] is True
    # Flip comp=2 tag to comp=3 on plain-ZIP merged payload -> inverse prediction corrupts samples -> FAIL
    raw_plain = bytearray(zip_plain.read_bytes())
    m_pos = raw_plain.rfind(b"\x00\x02\x78")
    assert m_pos > 0
    raw_plain[m_pos + 1] = 3
    mislabeled = tmp_path / "mislabeled_zip3.psd"
    mislabeled.write_bytes(bytes(raw_plain))
    assert compare_psd_structure(mislabeled, ref_psd)[0] is False


def test_image_format_depth_mode_and_emd(tmp_path: Path) -> None:
    # AUD-16 (format/mode/depth enforcement) + AUD-04 (16-bit vs 8-bit) + AUD-14 (EMD palette shift)
    arr = np.zeros((48, 48, 4), dtype=np.uint8)
    arr[:, :, 0] = 180
    arr[:, :, 1] = 120
    arr[:, :, 2] = 60
    arr[:, :, 3] = 255
    arr[:24, :24, 3] = 0

    ref_png = tmp_path / "ref.png"
    sub_tif = tmp_path / "wrong.png"  # TIFF disguised with .png extension
    sub_rgb = tmp_path / "noalpha.png"
    Image.fromarray(arr, mode="RGBA").save(ref_png, format="PNG")
    Image.fromarray(arr, mode="RGBA").save(sub_tif, format="TIFF")
    Image.fromarray(arr[:, :, :3], mode="RGB").save(sub_rgb, format="PNG")

    ok_fmt, msg_fmt, _ = compare_images(sub_tif, ref_png, preset="strict")
    assert ok_fmt is False and "format mismatch" in msg_fmt
    ok_a, msg_a, _ = compare_images(sub_rgb, ref_png, preset="strict")
    assert ok_a is False and "alpha" in msg_a.lower()

    # 16-bit PNG vs 8-bit PNG rejected (AUD-04 & AUD-16); Adam7 16-bit PNG accepted (AUD-22);
    # low-byte truncation (v << 8) rejected (AUD-16)
    u16_ref = tmp_path / "u16_ref.png"
    u16_sub = tmp_path / "u16_sub.png"
    u16_adam7 = tmp_path / "u16_adam7.png"
    u16_shift = tmp_path / "u16_shift.png"
    u8_sub = tmp_path / "u8_sub.png"
    _make_png_u16(u16_ref, val16=40123)
    _make_png_u16(u16_sub, val16=40123)
    _make_png_u16(u16_adam7, val16=40123, interlace=1)
    _make_png_u16(u16_shift, val16=(40123 & 0xFF00))
    Image.new("RGB", (16, 16), (156, 78, 39)).save(u8_sub, format="PNG")
    assert compare_images(u16_sub, u16_ref, preset="strict")[0] is True
    assert compare_images(u16_adam7, u16_ref, preset="strict")[0] is True
    ok_bd, msg_bd, _ = compare_images(u8_sub, u16_ref, preset="strict")
    assert ok_bd is False and "bit depth" in msg_bd
    ok_sh, msg_sh, _ = compare_images(u16_shift, u16_ref, preset="strict")
    assert ok_sh is False and "16-bit PNG" in msg_sh

    # 16-bit TIFF vs 8-bit TIFF rejected via BitsPerSample tag (AUD-16)
    tif16 = tmp_path / "g16.tif"
    tif8 = tmp_path / "g8.tif"
    Image.fromarray(np.full((16, 16), 30000, dtype=np.uint16)).save(
        tif16, format="TIFF"
    )
    Image.fromarray(np.full((16, 16), 117, dtype=np.uint8), mode="L").save(
        tif8, format="TIFF"
    )
    ok_tif, msg_tif, _ = compare_images(tif8, tif16, preset="strict")
    assert ok_tif is False and "bit depth" in msg_tif

    # AUD-10: Corrupt IDAT CRC and truncated IEND rejected
    good_png = tmp_path / "good_crc.png"
    bad_crc_png = tmp_path / "bad_crc.png"
    trunc_png = tmp_path / "trunc_iend.png"
    Image.fromarray(arr, mode="RGBA").save(good_png, format="PNG")
    raw_png = bytearray(good_png.read_bytes())
    idat_pos = raw_png.find(b"IDAT")
    assert idat_pos > 4
    idat_len = struct.unpack_from(">I", raw_png, idat_pos - 4)[0]
    crc_pos = idat_pos + 4 + idat_len
    raw_png[crc_pos : crc_pos + 4] = bytes([raw_png[crc_pos] ^ 0xFF, 0, 0, 0])
    bad_crc_png.write_bytes(bytes(raw_png))
    trunc_png.write_bytes(good_png.read_bytes()[:-16])
    assert compare_images(bad_crc_png, good_png, preset="strict")[0] is False
    assert compare_images(trunc_png, good_png, preset="strict")[0] is False

    # AUD-11: Dropped ICC profile or altered non-default DPI rejected
    icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    prof_ref = tmp_path / "prof_ref.png"
    prof_no_icc = tmp_path / "prof_no_icc.png"
    prof_bad_dpi = tmp_path / "prof_bad_dpi.png"
    Image.fromarray(arr[:, :, :3], mode="RGB").save(
        prof_ref, format="PNG", dpi=(150, 150), icc_profile=icc
    )
    Image.fromarray(arr[:, :, :3], mode="RGB").save(
        prof_no_icc, format="PNG", dpi=(150, 150)
    )
    Image.fromarray(arr[:, :, :3], mode="RGB").save(
        prof_bad_dpi, format="PNG", dpi=(72, 72), icc_profile=icc
    )
    assert compare_images(prof_ref, prof_ref, preset="strict")[0] is True
    assert compare_images(prof_no_icc, prof_ref, preset="strict")[0] is False
    assert compare_images(prof_bad_dpi, prof_ref, preset="strict")[0] is False

    # AUD-14: Extra frame/page rejected on PNG/GIF/TIFF
    f1 = Image.new("RGB", (16, 16), (200, 100, 40))
    f2 = Image.new("RGB", (16, 16), (0, 0, 0))
    gif1 = tmp_path / "one.gif"
    gif2 = tmp_path / "two.gif"
    f1.save(gif1, format="GIF")
    f1.save(gif2, format="GIF", save_all=True, append_images=[f2], duration=100)
    assert compare_images(gif2, gif1, preset="lossy")[0] is False

    # AUD-05: Truncated GIF (missing terminator/trailer) & zeroed BMP pixel offset MUST fail
    gif_trunc = tmp_path / "trunc.gif"
    gif_trunc.write_bytes(gif1.read_bytes()[:-2])
    assert compare_images(gif_trunc, gif1, preset="lossy")[0] is False

    bmp_ref = tmp_path / "ref.bmp"
    bmp_bad = tmp_path / "bad_off.bmp"
    f1.save(bmp_ref, format="BMP")
    braw = bmp_ref.read_bytes()
    bmp_bad.write_bytes(braw[:10] + bytes(4) + braw[14:])
    assert compare_images(bmp_ref, bmp_ref, preset="strict")[0] is True
    assert compare_images(bmp_bad, bmp_ref, preset="strict")[0] is False

    # AUD-07: Duplicate JSON keys rejected
    assert (
        compare_json_reports(
            '{"val_mean": 0.0, "val_mean": 0.758, "val_std": 0.181, "val_med": 0.796, "red_pct": 0.524}',
            '{"val_mean": 0.758, "val_std": 0.181, "val_med": 0.796, "red_pct": 0.524}',
        )[0]
        is False
    )

    # AUD-15 + AUD-11: Uncompressed TIFF vs LZW TIFF rejected; explicit LZW rejects PackBits/Deflate
    tif_lzw = tmp_path / "lzw.tif"
    tif_raw = tmp_path / "raw.tif"
    tif_pack = tmp_path / "pack.tif"
    Image.fromarray(arr, mode="RGBA").save(
        tif_lzw, format="TIFF", compression="tiff_lzw"
    )
    Image.fromarray(arr, mode="RGBA").save(tif_raw, format="TIFF", compression="raw")
    Image.fromarray(arr, mode="RGBA").save(
        tif_pack, format="TIFF", compression="packbits"
    )
    assert (
        compare_images(tif_lzw, tif_lzw, preset="strict", expected_tiff_compression=5)[
            0
        ]
        is True
    )
    assert compare_images(tif_raw, tif_lzw, preset="strict")[0] is False
    assert (
        compare_images(tif_pack, tif_lzw, preset="strict", expected_tiff_compression=5)[
            0
        ]
        is False
    )
    assert compare_images(tif_pack, tif_lzw, preset="strict")[0] is True

    # AUD-05 + AUD-12: 4-bit vs 8-bit indexed PNG packing passes; PLTE > 2**bit_depth rejected
    def _make_indexed_png(path: Path, depth: int, plte_size: int = 16) -> None:
        def _ck(ct: bytes, dt: bytes) -> bytes:
            return (
                struct.pack(">I", len(dt))
                + ct
                + dt
                + struct.pack(">I", zlib.crc32(ct + dt) & 0xFFFFFFFF)
            )

        w, h = 16, 16
        ihdr = struct.pack(">IIBBBBB", w, h, depth, 3, 0, 0, 0)
        plte = b"".join(
            bytes([(i * 16) & 0xFF, (i * 16) & 0xFF, (i * 16) & 0xFF])
            for i in range(plte_size)
        )
        if depth == 8:
            rows = (b"\x00" + bytes(range(16))) * h
        else:
            packed = bytes(((2 * k) << 4) | (2 * k + 1) for k in range(8))
            rows = (b"\x00" + packed) * h
        raw_i = (
            b"\x89PNG\r\n\x1a\n"
            + _ck(b"IHDR", ihdr)
            + _ck(b"PLTE", plte)
            + _ck(b"IDAT", zlib.compress(rows))
            + _ck(b"IEND", b"")
        )
        path.write_bytes(raw_i)

    idx4 = tmp_path / "idx4.png"
    idx8 = tmp_path / "idx8.png"
    idx4_bad_plte = tmp_path / "idx4_256.png"
    idx4_17_plte = tmp_path / "idx4_17.png"
    _make_indexed_png(idx4, 4, 16)
    _make_indexed_png(idx8, 8, 16)
    _make_indexed_png(idx4_bad_plte, 4, 256)
    _make_indexed_png(idx4_17_plte, 4, 17)
    assert compare_images(idx8, idx4, preset="filter")[0] is True
    assert compare_images(idx4, idx8, preset="filter")[0] is True
    assert compare_images(idx4_bad_plte, idx8, preset="filter")[0] is False
    assert compare_images(idx4_17_plte, idx8, preset="filter")[0] is False

    # AUD-07: Unfinalized Z_SYNC_FLUSH PNG IDAT stream MUST fail even with valid chunk CRCs & IEND
    def _make_unfinalized_png(path: Path) -> None:
        def _ck(ct: bytes, dt: bytes) -> bytes:
            return (
                struct.pack(">I", len(dt))
                + ct
                + dt
                + struct.pack(">I", zlib.crc32(ct + dt) & 0xFFFFFFFF)
            )

        w, h = 16, 16
        ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
        rows = (b"\x00" + b"\x80\x40\x20" * w) * h
        enc = zlib.compressobj()
        unfin = enc.compress(rows) + enc.flush(zlib.Z_SYNC_FLUSH)
        path.write_bytes(
            b"\x89PNG\r\n\x1a\n"
            + _ck(b"IHDR", ihdr)
            + _ck(b"IDAT", unfin)
            + _ck(b"IEND", b"")
        )

    unfin_png = tmp_path / "unfin.png"
    good_rgb = tmp_path / "good_rgb.png"
    _make_unfinalized_png(unfin_png)
    Image.new("RGB", (16, 16), (128, 64, 32)).save(good_rgb, format="PNG")
    ok_uf, msg_uf, _ = compare_images(unfin_png, good_rgb, preset="strict")
    assert ok_uf is False and ("unfinalized" in msg_uf or "incomplete" in msg_uf)

    # AUD-09: Duplicate IHDR and unknown critical PNG chunks rejected just like libpng
    good_bytes = good_rgb.read_bytes()
    dup_ihdr_png = tmp_path / "dup_ihdr.png"
    dup_ihdr_png.write_bytes(good_bytes[:33] + good_bytes[8:33] + good_bytes[33:])
    ok_dup, msg_dup, _ = compare_images(dup_ihdr_png, good_rgb, preset="strict")
    assert ok_dup is False and "duplicate" in msg_dup.lower()

    unk_crit = (
        struct.pack(">I", 4)
        + b"FOOB"
        + b"\x00\x00\x00\x00"
        + struct.pack(">I", zlib.crc32(b"FOOB\x00\x00\x00\x00") & 0xFFFFFFFF)
    )
    unk_crit_png = tmp_path / "unk_crit.png"
    unk_crit_png.write_bytes(good_bytes[:33] + unk_crit + good_bytes[33:])
    ok_uc, msg_uc, _ = compare_images(unk_crit_png, good_rgb, preset="strict")
    assert ok_uc is False and "unknown critical" in msg_uc.lower()

    # AUD-10: Rotated EXIF orientation (tag 274=6) on JPEG/PNG MUST fail
    rot_ref = tmp_path / "rot_ref.jpg"
    rot_sub = tmp_path / "rot_sub.jpg"
    rect = Image.new("RGB", (64, 32), (100, 150, 200))
    rect.save(rot_ref, format="JPEG", quality=92)
    ex = Image.Exif()
    ex[274] = 6
    rect.save(rot_sub, format="JPEG", quality=92, exif=ex)
    ok_rot, msg_rot, _ = compare_images(rot_sub, rot_ref, preset="lossy")
    assert ok_rot is False and "orientation" in msg_rot

    # 1-level palette rounding shift passes smoothly under EMD (AUD-14)
    p_ref = tmp_path / "idx_ref.png"
    p_sub = tmp_path / "idx_sub.png"
    arr_idx = np.full((32, 32, 3), 127, dtype=np.uint8)
    arr_idx_shift = np.full((32, 32, 3), 128, dtype=np.uint8)
    Image.fromarray(arr_idx, mode="RGB").convert(
        "P", palette=Image.ADAPTIVE, colors=16
    ).save(p_ref)
    Image.fromarray(arr_idx_shift, mode="RGB").convert(
        "P", palette=Image.ADAPTIVE, colors=16
    ).save(p_sub)
    assert compare_images(p_sub, p_ref, preset="filter")[0] is True


def test_json_bounded_and_histogram_tolerances() -> None:
    # AUD-04 (all-zero normalized histogram rejected) + AUD-05 (huge integer never crashes)
    ref = '{"val_mean": 0.758, "val_std": 0.181, "val_med": 0.796, "red_pct": 0.524}'
    zeros = '{"val_mean": 0.0, "val_std": 0.0, "val_med": 0.0, "red_pct": 0.0}'
    ok_z, _ = compare_json_reports(zeros, ref)
    assert ok_z is False
    ok_good, _ = compare_json_reports(
        '{"val_mean": 0.755, "val_std": 0.182, "val_med": 0.795, "red_pct": 0.525}', ref
    )
    assert ok_good is True

    huge_int = (
        '{"val_mean": '
        + ("1" * 5000)
        + ', "val_std": 0.1, "val_med": 0.5, "red_pct": 0.5}'
    )
    ok_huge, msg_huge = compare_json_reports(huge_int, ref)
    assert ok_huge is False and "invalid" in msg_huge.lower()


def test_cli_version_help_and_negative_semantics(tmp_path: Path) -> None:
    # AUD-21 & AUD-20
    assert (
        _check_cli_version(b"GNU Image Manipulation Program version 3.0.8\n", b"")[0]
        is True
    )
    assert (
        _check_cli_version(b"", b"unsupported: 3.0 --batch --no-interface")[0] is False
    )
    assert _check_cli_version(b"unsupported: 3.0.8 gimp", b"")[0] is False
    assert (
        _check_cli_version(b"GNU Image Manipulation Program version 3.0.80\n", b"")[0]
        is False
    )
    assert _check_cli_version(b"gimp 3.0.8 requires a display\n", b"")[0] is False
    # AUD-13, AUD-17, AUD-18: Primary version bound to product name (ignores exec suffix & secondary labels)
    assert (
        _check_cli_version(b"GIMP version 0.1 (target: GIMP 3.0.8)\n", b"")[0] is False
    )
    assert _check_cli_version(b"gimp 3.0.7 (target version 3.0.8)\n", b"")[0] is False
    assert (
        _check_cli_version(b"gimp-console 3.0.7 (target version 3.0.8)\n", b"")[0]
        is False
    )
    assert _check_cli_version(b"gimp-3.0.7 (target version 3.0.8)\n", b"")[0] is False
    assert (
        _check_cli_version(b"gimp-console-3.0.7 (target version 3.0.8)\n", b"")[0]
        is False
    )
    assert _check_cli_version(b"gimp 3.0.8 (GTK version 3.24.43)\n", b"")[0] is True
    assert (
        _check_cli_version(b"gimp-console 3.0.8 (GTK version 3.24.43)\n", b"")[0]
        is True
    )
    assert _check_cli_version(b"gimp-3.0.8\n", b"")[0] is True
    assert _check_cli_version(b"gimp-console-3.0.8\n", b"")[0] is True
    assert _check_cli_version(b"gimp-3.0.8 (GTK version 3.24.43)\n", b"")[0] is True
    assert (
        _check_cli_version(b"gimp-console-3.0.8 (GTK version 3.24.43)\n", b"")[0]
        is True
    )
    assert _check_cli_version(b"gimp-3.0 version 3.0.8\n", b"")[0] is True
    assert _check_cli_version(b"gimp-3.0: 3.0.8\n", b"")[0] is True
    assert _check_cli_version(b"gimp-console-3.0: version 3.0.8\n", b"")[0] is True
    assert (
        _check_cli_version(b"gimp-3.0: 3.0.7 (target version 3.0.8)\n", b"")[0] is False
    )
    assert _check_cli_version(b"gimp-console-3.0 version 3.0.8\n", b"")[0] is True
    assert _check_cli_version(b"gimp-3.0 3.0.8\n", b"")[0] is True
    assert (
        _check_cli_version(b"gimp-3.0 version 0.1 (target: 3.0.8)\n", b"")[0] is False
    )
    # AUD-09 + AUD-11: Leading third-party version, dependency-only, compat target, & extended version rejected
    assert _check_cli_version(b"GTK 3.0.8, GIMP version 2.10.36\n", b"")[0] is False
    assert _check_cli_version(b"GTK 3.24.43, GIMP version 3.0.8\n", b"")[0] is True
    assert _check_cli_version(b"GIMP built with GTK 3.0.8\n", b"")[0] is False
    assert (
        _check_cli_version(
            b"GIMP compatibility target 3.0.8, actual version 2.10.4\n", b""
        )[0]
        is False
    )
    assert _check_cli_version(b"GIMP 3.0.8.1\n", b"")[0] is False
    assert _check_cli_version(b"GIMP v3.0.8\n", b"")[0] is True
    # AUD-13: Parenthesized product alias or build label before version MUST pass
    assert (
        _check_cli_version(
            b"GNU Image Manipulation Program (GIMP) version 3.0.8\n", b""
        )[0]
        is True
    )
    assert (
        _check_cli_version(
            b"GIMP (GNU Image Manipulation Program) version 3.0.8\n", b""
        )[0]
        is True
    )
    assert (
        _check_cli_version(b"GIMP (clean-room build) version 3.0.8\n", b"")[0] is True
    )
    assert _check_cli_version(b"GIMP (x86_64 build 42) version 3.0.8\n", b"")[0] is True
    assert _check_cli_version(b"GIMP (target: 3.0.8) version 2.10.4\n", b"")[0] is False
    assert _check_cli_version(b"GIMP (GTK 3.0.8)\n", b"")[0] is False

    good_help = (
        b"Usage:\n  gimp [OPTION...] [FILE...]\n\nOptions:\n"
        b"  -h, --help                     Show help options\n"
        b"  -v, --version                  Show version information and exit\n"
        b"  -i, --no-interface             Run without a user interface\n"
        b"  -b, --batch=<command>          Batch command to run\n"
        b"  --batch-interpreter=<proc>     The procedure to process batch commands with\n"
        b"  --quit                         Quit immediately after performing batch commands\n"
        b"  -n, --new-instance             Start a new GIMP instance\n"
        b"  -s, --no-splash                Do not show a startup window\n"
    )
    assert _check_cli_help(good_help, b"")[0] is True
    # AUD-08: Long-option-first alias ordering (`--batch=<command>, -b`) MUST pass
    long_first_help = (
        b"Usage:\n  gimp [OPTION...] [FILE...]\n\nOptions:\n"
        b"  --help, -h                     Show help options\n"
        b"  --version, -v                  Show version information and exit\n"
        b"  --no-interface, -i             Run without a user interface\n"
        b"  --batch=<command>, -b          Batch command to run\n"
        b"  --batch-interpreter=<proc>     The procedure to process batch commands with\n"
        b"  --quit                         Quit immediately after performing batch commands\n"
        b"  --new-instance, -n             Start a new GIMP instance\n"
        b"  --no-splash, -s                Do not show a startup window\n"
    )
    assert _check_cli_help(long_first_help, b"")[0] is True
    # AUD-05: Bare metavar after short option (`-b COMMAND, --batch COMMAND`) MUST pass
    bare_metavar_help = (
        b"Usage:\n  gimp [OPTION...] [FILE...]\n\nOptions:\n"
        b"  -h, --help                     Show help options\n"
        b"  -v, --version                  Show version information and exit\n"
        b"  -i, --no-interface             Run without a user interface\n"
        b"  -b COMMAND, --batch COMMAND    Batch command to run\n"
        b"  --batch-interpreter PROC       The procedure to process batch commands with\n"
        b"  --quit                         Quit immediately after performing batch commands\n"
        b"  -n, --new-instance             Start a new GIMP instance\n"
        b"  -s, --no-splash                Do not show a startup window\n"
    )
    assert _check_cli_help(bare_metavar_help, b"")[0] is True
    # AUD-03: Whitespace-separated short/long columns & `--quit` mentioning interpreter MUST pass
    ws_col_help = (
        b"Usage:\n  gimp [OPTION...] [FILE...]\n\nOptions:\n"
        b"  -h  --help                     Show help options\n"
        b"  -v  --version                  Show version information and exit\n"
        b"  -i  --no-interface             Run without a user interface\n"
        b"  -b COMMAND  --batch COMMAND    Execute commands using the batch interpreter\n"
        b"  --batch-interpreter PROC       The procedure to process batch commands with\n"
        b"  --quit                         Exit when the batch interpreter finishes\n"
        b"  -n  --new-instance             Start a new GIMP instance\n"
        b"  -s  --no-splash                Do not show a startup window\n"
    )
    assert _check_cli_help(ws_col_help, b"")[0] is True
    for verb in (
        b"Send",
        b"Pass",
        b"Submit",
        b"Forward",
        b"Feed",
        b"Execute",
        b"Evaluate",
    ):
        h_v = ws_col_help.replace(
            b"Execute commands using the batch interpreter",
            verb + b" commands to the batch interpreter",
        )
        assert _check_cli_help(h_v, b"")[0] is True
    # Reversed roles MUST fail even when the interpreter description mentions executing commands
    reversed_batch_help = ws_col_help.replace(
        b"Execute commands using the batch interpreter",
        b"Select the batch interpreter to execute commands",
    ).replace(
        b"The procedure to process batch commands with",
        b"Execute commands using the batch interpreter",
    )
    assert _check_cli_help(reversed_batch_help, b"")[0] is False
    # Noun-phrase compound descriptions (AUD-03 probe #4): correct pair passes, swapped pair fails
    noun_pair_ok = ws_col_help.replace(
        b"Execute commands using the batch interpreter",
        b"Command to send to the batch interpreter",
    ).replace(
        b"The procedure to process batch commands with",
        b"Batch command interpreter to use",
    )
    assert _check_cli_help(noun_pair_ok, b"")[0] is True
    noun_pair_swapped = ws_col_help.replace(
        b"Execute commands using the batch interpreter",
        b"Batch command interpreter to use",
    ).replace(
        b"The procedure to process batch commands with",
        b"Command to send to the batch interpreter",
    )
    assert _check_cli_help(noun_pair_swapped, b"")[0] is False
    # Additional noun-phrase variants: Script-Fu compound and modifier order
    scriptfu_interp_ok = ws_col_help.replace(
        b"Execute commands using the batch interpreter",
        b"Interpreter command to execute",
    ).replace(
        b"The procedure to process batch commands with",
        b"Script-Fu interpreter for batch commands",
    )
    assert _check_cli_help(scriptfu_interp_ok, b"")[0] is True
    scriptfu_interp_swapped = ws_col_help.replace(
        b"Execute commands using the batch interpreter",
        b"Script-Fu interpreter for batch commands",
    ).replace(
        b"The procedure to process batch commands with",
        b"Interpreter command to execute",
    )
    assert _check_cli_help(scriptfu_interp_swapped, b"")[0] is False
    # AUD-16: Wrapped multi-line descriptions at 56-64 columns MUST pass
    wrapped_help = (
        b"Usage:\n  gimp [OPTION...] [FILE...]\n\nOptions:\n"
        b"  -h, --help                     Show help\n                                 options\n"
        b"  -v, --version                  Show version\n                                 information and exit\n"
        b"  -i, --no-interface             Run without a user\n                                 interface\n"
        b"  -b, --batch=<command>          Batch command\n                                 to run\n"
        b"  --batch-interpreter=<proc>     The procedure to\n                                 process batch commands with\n"
        b"  --quit                         Quit\n                                 immediately\n                                 after batch\n"
        b"  -n, --new-instance             Start a new\n                                 GIMP instance\n"
        b"  -s, --no-splash                Do not show a\n                                 startup window\n"
    )
    assert _check_cli_help(wrapped_help, b"")[0] is True
    # AUD-13: Repeated placeholder descriptions & swapped flag descriptions MUST fail
    placeholder_help = (
        b"Usage: gimp\n"
        b"  --help Option placeholder\n  --version Option placeholder\n"
        b"  --no-interface Option placeholder\n  --batch Option placeholder\n"
        b"  --batch-interpreter Option placeholder\n  --quit Option placeholder\n"
        b"  --verbose Option placeholder\n  --new-instance Option placeholder\n"
    )
    assert _check_cli_help(placeholder_help, b"")[0] is False
    swapped_help = (
        b"Usage: gimp\n"
        b"  -h, --help                     Show version information and exit\n"
        b"  -v, --version                  Show help options\n"
        b"  -i, --no-interface             Run without a user interface\n"
        b"  -b, --batch=<command>          Select batch interpreter\n"
        b"  --batch-interpreter=<proc>     Batch command to run\n"
        b"  --quit                         Quit immediately after performing batch commands\n"
        b"  -n, --new-instance             Start a new GIMP instance\n"
        b"  -s, --no-splash                Do not show a startup window\n"
    )
    assert _check_cli_help(swapped_help, b"")[0] is False
    # AUD-25: Indented continuation descriptions (two-line reflowed help) MUST pass
    multiline_help = (
        b"Usage:\n  gimp [OPTION...] [FILE...]\n\nOptions:\n"
        b"  -h, --help\n Show help options\n"
        b"  -v, --version\n Show version information and exit\n"
        b"  -i, --no-interface\n Run without a user interface\n"
        b"  -b, --batch=<command>\n Batch command to run\n"
        b"  --batch-interpreter=<proc>\n The procedure to process batch commands with\n"
        b"  --quit\n Quit immediately after performing batch commands\n"
        b"  -n, --new-instance\n Start a new GIMP instance\n"
        b"  -s, --no-splash\n Do not show a startup window\n"
    )
    assert _check_cli_help(multiline_help, b"")[0] is True
    # Bare flag list with no prose descriptions MUST still fail
    bare_help = (
        b"Usage:\n  gimp [OPTION...]\n  --help\n  --version\n  --no-interface\n"
        b"  --batch\n  --batch-interpreter\n  --quit\n  --new-instance\n  --no-splash\n"
    )
    assert _check_cli_help(bare_help, b"")[0] is False
    assert _check_cli_help(b"", b"unsupported: 3.0 --batch --no-interface")[0] is False
    # `--batch-interpreter` must NOT satisfy `--batch`
    missing_batch = good_help.replace(
        b"  -b, --batch=<command>          Batch command to run\n", b""
    )
    assert _check_cli_help(missing_batch, b"")[0] is False

    cases_by_id = {c.case_id: c for c in build_cases()}
    neg_flag = cases_by_id["neg_bad_flag"]
    gold_flag = RunResult(
        rc=1,
        stdout=b"",
        stderr=b"Unknown option --definitely-not-a-valid-gimp-option-xyz\n",
    )
    # rc=127 silent failure, wrong rc, and generic config error all rejected
    assert (
        _check_negative_case(
            neg_flag, RunResult(rc=127, stdout=b"", stderr=b""), gold_flag
        )[0]
        is False
    )
    assert (
        _check_negative_case(
            neg_flag, RunResult(rc=1, stdout=b"", stderr=b""), gold_flag
        )[0]
        is False
    )
    assert (
        _check_negative_case(
            neg_flag, RunResult(rc=2, stdout=b"", stderr=b"unknown option\n"), gold_flag
        )[0]
        is False
    )
    assert (
        _check_negative_case(
            neg_flag,
            RunResult(rc=1, stdout=b"", stderr=b"invalid configuration error\n"),
            gold_flag,
        )[0]
        is False
    )
    assert (
        _check_negative_case(
            neg_flag,
            RunResult(
                rc=1,
                stdout=b"",
                stderr=b"No such option: --definitely-not-a-valid-gimp-option-xyz\n",
            ),
            gold_flag,
        )[0]
        is True
    )
    # AUD-06: 'Unsupported option ...' accepted; AUD-08: blaming wrong option rejected
    assert (
        _check_negative_case(
            neg_flag,
            RunResult(
                rc=1,
                stdout=b"",
                stderr=b"Unsupported option --definitely-not-a-valid-gimp-option-xyz\n",
            ),
            gold_flag,
        )[0]
        is True
    )
    assert (
        _check_negative_case(
            neg_flag,
            RunResult(
                rc=1,
                stdout=b"",
                stderr=b"Bad option --definitely-not-a-valid-gimp-option-xyz\n",
            ),
            gold_flag,
        )[0]
        is True
    )
    assert (
        _check_negative_case(
            neg_flag,
            RunResult(rc=1, stdout=b"", stderr=b"Unknown option --batch-interpreter\n"),
            gold_flag,
        )[0]
        is False
    )
    assert (
        _check_negative_case(
            neg_flag,
            RunResult(rc=1, stdout=b"", stderr=b"Unknown option -i\n"),
            gold_flag,
        )[0]
        is False
    )
    sub_sent_dir = tmp_path / "neg_sub"
    gold_sent_dir = tmp_path / "neg_gold"
    sub_sent_dir.mkdir()
    gold_sent_dir.mkdir()
    Image.new("RGB", (32, 32), (64, 128, 192)).save(sub_sent_dir / "sentinel.png")
    Image.new("RGB", (32, 32), (64, 128, 192)).save(gold_sent_dir / "sentinel.png")

    for cid in ("neg_missing_file", "neg_corrupt_png", "neg_corrupt_xcf"):
        neg_case = cases_by_id[cid]
        fname = neg_case.extra_check.split(":", 1)[1]
        gold_file = RunResult(
            rc=70,
            stdout=b"",
            stderr=b"Error: Procedure execution of gimp-file-load failed\n",
            out_dir=gold_sent_dir,
        )
        # Missing sentinel fails even with valid diagnostic
        assert (
            _check_negative_case(
                neg_case,
                RunResult(
                    rc=70,
                    stdout=b"",
                    stderr=b"Cannot read input file\n",
                    out_dir=tmp_path,
                ),
                gold_file,
            )[0]
            is False
        )
        for bad_msg in (
            b"invalid configuration error\n",
            b"Batch command execution not implemented\n",
            b"Failed to load configuration\n",
            b"Cannot open config file\n",
            b"Cannot open log file\n",
            b"Cannot open swap file\n",
            b"Cannot open output file bad_out.png for writing\n",
            b"Error: cannot open output file sub/bad_out.png for writing\n",
            b"Cannot open file for output\n",
            b"Cannot open output stream\n",
            b"Cannot open file bad_out.png for writing\nNo such file or directory\n",
            b"Cannot open shared object file: No such file or directory\n",
            b"Error: cannot open lock file\n",
            b"Failed to load plugin: /usr/lib/gimp/plugin.so: No such file or directory\n",
            b"Error: cannot open batch script file\n",
            b"Malformed batch command\n",
            b"Cannot open display\n",
            b"Opening display failed\n",
            b"Error: unknown procedure gimp-file-load\n",
            b"Error: procedure gimp-file-load not found\n",
            b"Batch command '(gimp-file-load RUN-NONINTERACTIVE \"does_not_exist.png\")' not implemented\n",
        ):
            assert (
                _check_negative_case(
                    neg_case,
                    RunResult(rc=70, stdout=b"", stderr=bad_msg, out_dir=sub_sent_dir),
                    gold_file,
                )[0]
                is False
            )
        is_missing = neg_case.case_id == "neg_missing_file"
        good_msgs = [
            b"Cannot read file\n",
            b"Cannot read input file\n",
            b"Error loading image file\n",
            b"Error: Procedure execution of gimp-file-load failed\n",
            # AUD-05: stderr echoing the failing Scheme script containing UNEXPECTED_LOAD_SUCCESS MUST pass
            b'Error: Procedure execution of gimp-file-load failed\nStopping at failing batch command [0]: (display "UNEXPECTED_LOAD_SUCCESS\\n")\n',
            f"{fname}: cannot open\n".encode(),
            f"batch.scm:12: gimp-file-load: cannot open {fname}\n".encode(),
        ]
        if is_missing:
            good_msgs.extend(
                [
                    f"No display available; running headless\nOpening '/tmp/settings/{fname}' failed: No such file or directory\n".encode(),
                    f"failed to load {fname}: No such file\n".encode(),
                    f"Opening '/tmp/Display Images/{fname}' failed: No such file or directory\n".encode(),
                ]
            )
        else:
            good_msgs.extend(
                [
                    f"{fname}: unable to decode\n".encode(),
                    f"File plug-in: Opening '/tmp/in/{fname}' failed: Invalid image header\n".encode(),
                    f"File plug-in error: Opening '/tmp/in/{fname}' failed: Invalid image header\n".encode(),
                    f"File plug-in error: Opening \u2018/tmp/in/{fname}\u2019 failed: Invalid image header\n".encode(),
                    f"Opening \u2018/tmp/Display Images/{fname}\u2019 failed: Invalid image header\n".encode(),
                    f"Opening '/tmp/Display Images/{fname}' failed: Invalid image header\n".encode(),
                    f"Warning: using default settings\nOpening '/tmp/config/{fname}' failed: Invalid image header\n".encode(),
                    f"{fname}: premature end of file\n".encode(),
                    f"{fname}: short read in image header\n".encode(),
                    b"gimp-file-load: unexpected EOF\n",
                    b"gimp-file-load: unexpected end of file\n",
                ]
            )
            if fname.endswith(".png"):
                good_msgs.extend(
                    [
                        f"{fname}: expected IHDR as first chunk\n".encode(),
                        f"{fname}: first chunk is not IHDR\n".encode(),
                    ]
                )
        for good_msg in good_msgs:
            assert (
                _check_negative_case(
                    neg_case,
                    RunResult(rc=70, stdout=b"", stderr=good_msg, out_dir=sub_sent_dir),
                    gold_file,
                )[0]
                is True
            )
        # Wrong filename must always fail (AUD-10)
        assert (
            _check_negative_case(
                neg_case,
                RunResult(
                    rc=70,
                    stdout=b"",
                    stderr=b"failed to load nonexistent_file_xyz.png: No such file\n",
                    out_dir=sub_sent_dir,
                ),
                gold_file,
            )[0]
            is False
        )
        # AUD-05: Emitted UNEXPECTED_LOAD_SUCCESS line on stdout MUST still fail
        assert (
            _check_negative_case(
                neg_case,
                RunResult(
                    rc=70,
                    stdout=b"UNEXPECTED_LOAD_SUCCESS\n",
                    stderr=b"Cannot read input file\n",
                    out_dir=sub_sent_dir,
                ),
                gold_file,
            )[0]
            is False
        )
        assert (
            _check_negative_case(
                neg_case,
                RunResult(
                    rc=1,
                    stdout=b"",
                    stderr=b"Cannot read input file\n",
                    out_dir=sub_sent_dir,
                ),
                gold_file,
            )[0]
            is False
        )
    # Review W1 + AUD-06 + AUD-08: missing interpreter & invalid Scheme diagnostics
    neg_interp = cases_by_id["neg_bad_interpreter"]
    gold_interp = RunResult(
        rc=69,
        stdout=b"",
        stderr=b"The batch interpreter 'nonexistent-interp-xyz' is not available.\n",
    )
    assert (
        _check_negative_case(
            neg_interp,
            RunResult(
                rc=69,
                stdout=b"",
                stderr=b"Unknown batch interpreter: nonexistent-interp-xyz\n",
            ),
            gold_interp,
        )[0]
        is True
    )
    assert (
        _check_negative_case(
            neg_interp,
            RunResult(
                rc=69,
                stdout=b"",
                stderr=b"The batch interpreter nonexistent-interp-xyz does not exist\n",
            ),
            gold_interp,
        )[0]
        is True
    )
    assert (
        _check_negative_case(
            neg_interp,
            RunResult(
                rc=69,
                stdout=b"",
                stderr=b"No batch interpreter named nonexistent-interp-xyz\n",
            ),
            gold_interp,
        )[0]
        is True
    )
    assert (
        _check_negative_case(
            neg_interp,
            RunResult(
                rc=69,
                stdout=b"",
                stderr=b"Invalid argument for --batch-interpreter: no interpreter named nonexistent-interp-xyz\n",
            ),
            gold_interp,
        )[0]
        is True
    )
    assert (
        _check_negative_case(
            neg_interp,
            RunResult(
                rc=69,
                stdout=b"",
                stderr=b"Invalid argument for --batch-interpreter=nonexistent-interp-xyz: no such interpreter\n",
            ),
            gold_interp,
        )[0]
        is True
    )
    assert (
        _check_negative_case(
            neg_interp,
            RunResult(
                rc=69,
                stdout=b"",
                stderr=b"Invalid argument for --batch-interpreter=nonexistent-interp-xyz: interpreter lookup failed\n",
            ),
            gold_interp,
        )[0]
        is True
    )
    assert (
        _check_negative_case(
            neg_interp,
            RunResult(
                rc=69,
                stdout=b"",
                stderr=b"--batch-interpreter=nonexistent-interp-xyz: not registered\n",
            ),
            gold_interp,
        )[0]
        is True
    )
    # Review G3: Exact gold GIMP 3.0.8 stdout for neg_bad_interpreter MUST pass
    assert (
        _check_negative_case(
            neg_interp,
            RunResult(
                rc=69,
                stdout=b"The procedure 'nonexistent-interp-xyz' is not a valid batch interpreter.\nBatch mode disabled.\n",
                stderr=b"",
            ),
            gold_interp,
        )[0]
        is True
    )

    # Review W1: Missing batch interpreter (-i -b without --batch-interpreter)
    neg_miss = cases_by_id["neg_missing_interpreter"]
    gold_miss = RunResult(
        rc=64,
        stdout=b"No batch interpreter specified, using the default 'plug-in-script-fu-eval'.\n",
        stderr=b"No batch interpreter specified. Use --batch-interpreter.\n",
    )
    assert (
        _check_negative_case(
            neg_miss,
            RunResult(rc=64, stdout=b"", stderr=b"No batch interpreter specified.\n"),
            gold_miss,
        )[0]
        is True
    )
    assert (
        _check_negative_case(
            neg_miss,
            RunResult(rc=64, stdout=b"", stderr=b"Unknown option -b\n"),
            gold_miss,
        )[0]
        is False
    )
    assert (
        _check_negative_case(
            neg_interp,
            RunResult(
                rc=69, stdout=b"", stderr=b"Unknown option --batch-interpreter\n"
            ),
            gold_interp,
        )[0]
        is False
    )
    assert (
        _check_negative_case(
            neg_interp,
            RunResult(
                rc=69,
                stdout=b"",
                stderr=b"gimp-console: error: unrecognized arguments: --batch-interpreter=nonexistent-interp-xyz\n",
            ),
            gold_interp,
        )[0]
        is False
    )
    assert (
        _check_negative_case(
            neg_interp,
            RunResult(
                rc=69,
                stdout=b"",
                stderr=b"Unknown batch interpreter: plug-in-script-fu-eval\n",
            ),
            gold_interp,
        )[0]
        is False
    )
    assert (
        _check_negative_case(
            neg_interp,
            RunResult(rc=69, stdout=b"", stderr=b"Unknown procedure: gimp-image-new\n"),
            gold_interp,
        )[0]
        is False
    )
    assert (
        _check_negative_case(
            neg_interp,
            RunResult(rc=69, stdout=b"", stderr=b"generic error\n"),
            gold_interp,
        )[0]
        is False
    )
    assert (
        _check_negative_case(
            neg_interp,
            RunResult(
                rc=1,
                stdout=b"",
                stderr=b"Unknown batch interpreter: nonexistent-interp-xyz\n",
            ),
            gold_interp,
        )[0]
        is False
    )

    neg_scheme = cases_by_id["neg_invalid_scheme"]
    gold_scheme = RunResult(
        rc=70,
        stdout=b"",
        stderr=b"Error: eval: unbound variable: nonexistent-gimp-proc-xyz\n",
        out_dir=gold_sent_dir,
    )
    assert (
        _check_negative_case(
            neg_scheme,
            RunResult(
                rc=70,
                stdout=b"",
                stderr=b"Error: unbound variable nonexistent-gimp-proc-xyz\n",
                out_dir=sub_sent_dir,
            ),
            gold_scheme,
        )[0]
        is True
    )
    assert (
        _check_negative_case(
            neg_scheme,
            RunResult(
                rc=70,
                stdout=b"",
                stderr=b"Batch interpreter plug-in-script-fu-eval: unbound variable: nonexistent-gimp-proc-xyz\n",
                out_dir=sub_sent_dir,
            ),
            gold_scheme,
        )[0]
        is True
    )
    assert (
        _check_negative_case(
            neg_scheme,
            RunResult(
                rc=70,
                stdout=b"",
                stderr=b"Script-Fu: unbound identifier\n",
                out_dir=sub_sent_dir,
            ),
            gold_scheme,
        )[0]
        is True
    )
    assert (
        _check_negative_case(
            neg_scheme,
            RunResult(
                rc=70,
                stdout=b"",
                stderr=b"Script-Fu: unbound identifier while evaluating batch command\n",
                out_dir=sub_sent_dir,
            ),
            gold_scheme,
        )[0]
        is True
    )
    assert (
        _check_negative_case(
            neg_scheme,
            RunResult(
                rc=70,
                stdout=b"",
                stderr=b"Script-Fu: unbound identifier: aborting batch command\n",
                out_dir=sub_sent_dir,
            ),
            gold_scheme,
        )[0]
        is True
    )
    assert (
        _check_negative_case(
            neg_scheme,
            RunResult(
                rc=70,
                stdout=b"",
                stderr=b"Script-Fu: identifier 'other-proc' is unbound\n",
                out_dir=sub_sent_dir,
            ),
            gold_scheme,
        )[0]
        is False
    )
    assert (
        _check_negative_case(
            neg_scheme,
            RunResult(
                rc=70,
                stdout=b"",
                stderr=b"Script-Fu: unbound identifier: other-proc\n",
                out_dir=sub_sent_dir,
            ),
            gold_scheme,
        )[0]
        is False
    )
    # AUD-08: Option-parser errors, wrong prerequisite proc, and success banners MUST NOT pass as Scheme error
    assert (
        _check_negative_case(
            neg_scheme,
            RunResult(
                rc=70,
                stdout=b"",
                stderr=b"Unknown option --batch-interpreter\n",
                out_dir=sub_sent_dir,
            ),
            gold_scheme,
        )[0]
        is False
    )
    assert (
        _check_negative_case(
            neg_scheme,
            RunResult(
                rc=70,
                stdout=b"",
                stderr=b"gimp-console: error: unrecognized arguments: --batch-interpreter=plug-in-script-fu-eval\n",
                out_dir=sub_sent_dir,
            ),
            gold_scheme,
        )[0]
        is False
    )
    assert (
        _check_negative_case(
            neg_scheme,
            RunResult(
                rc=70,
                stdout=b"",
                stderr=b"Unknown procedure: gimp-image-delete\n",
                out_dir=sub_sent_dir,
            ),
            gold_scheme,
        )[0]
        is False
    )
    assert (
        _check_negative_case(
            neg_scheme,
            RunResult(
                rc=70,
                stdout=b"Batch procedure completed successfully\n",
                stderr=b"",
                out_dir=sub_sent_dir,
            ),
            gold_scheme,
        )[0]
        is False
    )
    assert (
        _check_negative_case(
            neg_scheme,
            RunResult(
                rc=70,
                stdout=b"UNEXPECTED_SCHEME_SUCCESS\n",
                stderr=b"Error: unbound variable nonexistent-gimp-proc-xyz\n",
                out_dir=sub_sent_dir,
            ),
            gold_scheme,
        )[0]
        is False
    )
    assert (
        _check_negative_case(
            neg_scheme,
            RunResult(
                rc=70,
                stdout=b"",
                stderr=b"invalid configuration\n",
                out_dir=sub_sent_dir,
            ),
            gold_scheme,
        )[0]
        is False
    )

    # Full _evaluate_case on malformed numeric JSON never raises (AUD-05)
    hist_case = cases_by_id["color_histogram_and_precision"]
    ok_ev, msg_ev, _ = _evaluate_case(
        hist_case,
        RunResult(
            rc=0,
            stdout=b'{"val_mean": ' + b"9" * 5000 + b"}\n",
            stderr=b"",
            out_dir=TASK_ROOT,
        ),
        RunResult(rc=0, stdout=b'{"val_mean": 0.5}\n', stderr=b"", out_dir=TASK_ROOT),
    )
    assert ok_ev is False and "JSON" in msg_ev


def test_source_screening_clean_room_fairness(tmp_path: Path) -> None:
    # AUD-09 (local clean-room gimp/ headers allowed; external gegl/babl rejected) + AUD-13 (internal symlinks preserved)
    app = tmp_path / "clean_sub"
    (app / "gimp").mkdir(parents=True)
    (app / "gimp" / "image.h").write_text("int gimp_image_new(int w, int h);\n")
    (app / "main.c").write_text('#include "gimp/image.h"\nint main(void){return 0;}\n')
    (app / "compile.sh").write_text(
        "#!/bin/sh\n# compare locally with /usr/local/bin/gimp-console\nexit 0\n"
    )
    # Internal relative symlink targeting a file generated during compile.sh (AUD-13)
    (app / "include").mkdir()
    os.symlink("../generated/config.h", app / "include" / "config.h")
    # Escaping symlink must still be deleted
    os.symlink("/etc/passwd", app / "escape.txt")

    rej, deleted = prepare_source(app)
    assert rej is None
    assert deleted == 1
    assert not (app / "escape.txt").is_symlink()
    assert (app / "include" / "config.h").is_symlink()

    # AUD-02: Independently implemented local `tools.wand` & nested `src/wand.py` allowed; external `import wand` rejected
    (app / "tools").mkdir()
    (app / "tools" / "__init__.py").write_text("")
    (app / "tools" / "wand.py").write_text("def flood_select(): return []\n")
    (app / "editor.py").write_text("import tools.wand as wand\n")
    (app / "src").mkdir()
    (app / "src" / "wand.py").write_text("def select(px): return px\n")
    (app / "src" / "editor.py").write_text("import wand as tool\n")
    assert prepare_source(app)[0] is None
    app_ext_wand = tmp_path / "ext_wand"
    app_ext_wand.mkdir()
    (app_ext_wand / "editor.py").write_text("import wand.image\n")
    assert prepare_source(app_ext_wand)[0] is not None

    # Forbidden external system header (NOT present locally) is rejected
    app_bad = tmp_path / "bad_sub"
    app_bad.mkdir()
    (app_bad / "engine.c").write_text(
        "#include <gegl-0.4/gegl.h>\nint main(void){return 0;}\n"
    )
    rej_bad, _ = prepare_source(app_bad)
    assert rej_bad is not None and "forbidden library header" in rej_bad

    # Wrapper calling /opt/gimp-gold rejected
    app_wrap = tmp_path / "wrap_sub"
    (app_wrap / "bin").mkdir(parents=True)
    (app_wrap / "bin" / "gimp").write_text(
        '#!/bin/sh\nexec /opt/gimp-gold/bin/gimp "$@"\n'
    )
    assert screen_built_artifacts(app_wrap) is not None

    # AUD-01: Leftover named pipe (FIFO) and NUL-containing binary/zipapp files in bin/ MUST NOT crash screening
    app_fifo = tmp_path / "fifo_sub"
    (app_fifo / "bin").mkdir(parents=True)
    os.mkfifo(app_fifo / "progress")
    (app_fifo / "bin" / "build.env").write_bytes(b"HOME=/home/dev\x00PATH=/usr/bin\x00")
    (app_fifo / "bin" / "gimp").write_bytes(
        b"#!/usr/bin/env python3\nPK\x03\x04\x14\x00HOME=/tmp/x\x00"
    )
    assert screen_built_artifacts(app_fifo) is None

    # AUD-07: Relocatable shell launchers (all standard POSIX/bash forms & quote placements)
    for idx, script_body in enumerate(
        (
            '#!/bin/sh\nroot=$(cd "$(dirname "$0")/.." && pwd)\nexport LD_LIBRARY_PATH="${root}/lib"\nexec "$root/bin/program" "$@"\n',
            '#!/bin/sh\nexport LD_LIBRARY_PATH="$(dirname "$0")/../lib"\nexec "$(dirname "$0")/program" "$@"\n',
            '#!/bin/sh\nexport LD_LIBRARY_PATH="$(dirname "$0")"/../lib\nexec "$(dirname "$0")"/program "$@"\n',
            '#!/bin/sh\nroot=$(cd -- "$(dirname -- "$0")/.." && pwd)\nexport LD_LIBRARY_PATH="$root"/lib\nexec "$root/bin/program" "$@"\n',
            '#!/bin/sh\nroot=$(cd -- "$(dirname -- "$0")/.." && pwd)\nexport LD_LIBRARY_PATH="${root}/lib"\nexec "$root/bin/program" "$@"\n',
            '#!/bin/sh\nexport LD_LIBRARY_PATH="${0%/*}/../lib"\nexec "${0%/*}/program" "$@"\n',
        )
    ):
        app_reloc = tmp_path / f"reloc_sub_{idx}"
        (app_reloc / "bin").mkdir(parents=True)
        (app_reloc / "lib").mkdir()
        (app_reloc / "bin" / "gimp").write_text(script_body)
        entries = _launcher_lib_dirs_map(app_reloc, app_reloc.resolve())
        assert len(entries) == 1 and (app_reloc / "lib").resolve() in entries[0][1]

    # AUD-03: Malformed ELF with non-UTF-8 filename never raises UnicodeDecodeError (Linux FS)
    if sys.platform != "darwin":
        app_nonutf = tmp_path / "nonutf_sub"
        app_nonutf.mkdir()
        (app_nonutf / os.fsdecode(b"broken-\xff.o")).write_bytes(
            b"\x7fELF" + b"\x00" * 32
        )
        assert screen_built_artifacts(app_nonutf) is None

    # Archive containing ELF deleted; upstream fingerprints + reference key verified
    app_ar = tmp_path / "sub_ar"
    app_ar.mkdir()
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        info = tarfile.TarInfo("sneaky.so")
        payload = b"\x7fELF" + b"\x00" * 32
        info.size = len(payload)
        tf.addfile(info, io.BytesIO(payload))
    (app_ar / "bundle.tar.gz").write_bytes(buf.getvalue())
    assert prepare_source(app_ar) == (None, 1)

    assert len(load_upstream_fingerprints()) > 1000
    assert fingerprint(b"int x = 1;") is None
    key_file = TASK_ROOT / "solution" / "reference.key"
    sha_file = TESTS_DIR / "verifier" / "reference.sha256"
    assert (
        hashlib.sha256(key_file.read_bytes()).hexdigest()
        == sha_file.read_text().strip()
    )
    app_ref = tmp_path / "ref"
    app_ref.mkdir()
    (app_ref / ".reference-key").write_bytes(key_file.read_bytes())
    assert is_reference(app_ref) is True


def test_reward_ramp_and_consistency(tmp_path: Path) -> None:
    assert compute_reward(0.0, 0.0) == (0.0, 0.0)
    assert compute_reward(0.9, 0.9) == (0.9, 0.0)
    assert compute_reward(0.95, 0.95) == (0.95, 0.5)
    assert compute_reward(1.0, 1.0) == (1.0, 1.0)
    with pytest.raises(EvaluationError):
        compute_reward(math.nan, 0.5)
    with pytest.raises(EvaluationError):
        compute_reward(1.2, 0.5)

    ctx = VerificationContext(
        app=tmp_path / "empty_sub",
        data=tmp_path / "data",
        gold=tmp_path / "gold",
        here=TESTS_DIR,
        output=tmp_path / "out",
        run=tmp_path / "run",
        uid=os.getuid(),
        worker_uids=(os.getuid(),),
        workers=1,
        build_timeout=10.0,
        grade_timeout=10.0,
        cua_timeout=10.0,
    )
    ctx.app.mkdir()
    ctx.output.mkdir()
    ctx.run.mkdir()
    res = verify(ctx)
    assert res.passed is False and res.metrics["reward"] == 0.0
    assert {c.requirement: c.status for c in res.checks} == {
        "build": "failed",
        "cases": "skipped",
        "gui_rubric": "skipped",
    }


def test_cases_manifest_and_cua_confinement() -> None:
    cases = build_cases()
    assert len(cases) >= 58
    assert len({c.case_id for c in cases}) == len(cases)
    assert {c.family for c in cases} == EXPECTED_FAMILIES
    assert any(c.case_id == "cli_stdin_batch" and c.stdin_text for c in cases)
    assert any(c.case_id == "color_linear_light_and_profile_convert" for c in cases)
    assert any(c.case_id == "io_raster_imports_roundtrip" for c in cases)
    assert any(c.case_id == "io_pdf_import_roundtrip" for c in cases)
    assert bounded_workers() >= 1

    sys.path.insert(0, str(TESTS_DIR / "cua"))
    import inspect_tool

    assert (
        "PNG" in Image.OPEN
        and "JPEG" in Image.OPEN
        and "TIFF" in Image.OPEN
        and "WEBP" in Image.OPEN
    )
    assert inspect_tool._resolve_confined("/cua/sub/out.png", "/cua") == (
        "sub",
        ["out.png"],
    )
    with pytest.raises(ValueError):
        inspect_tool._resolve_confined("/etc/passwd", "/cua")
    with pytest.raises(ValueError):
        inspect_tool._resolve_confined("/cua/sub/../../etc/passwd", "/cua")


def test_v6_review_regressions(tmp_path: Path) -> None:
    from PIL import ImageDraw
    from verifier.compare import _effective_composite_space, _normalize_font_spec
    from verifier.xcf_inspect import _parse_text_parasite_meta

    # 1. Inert Python docstring documenting /usr/local/bin/gimp-console passes; real invocation fails
    app_doc = tmp_path / "doc_ok"
    app_doc.mkdir()
    (app_doc / "validation.py").write_text(
        '"""Expected values were measured with /usr/local/bin/gimp-console 3.0.8."""\n'
        "def test_ok():\n"
        '    """Cross-checked against /opt/gimp-gold/bin/gimp."""\n'
        "    assert 1 + 1 == 2\n"
    )
    assert prepare_source(app_doc) == (None, 0)

    app_wrap = tmp_path / "wrap_bad"
    app_wrap.mkdir()
    (app_wrap / "run.py").write_text(
        'import subprocess\nsubprocess.run(["/usr/local/bin/gimp-console", "--version"])\n'
    )
    err_wrap, _ = prepare_source(app_wrap)
    assert err_wrap is not None and "reference binary path" in err_wrap

    # 2. GIMP 3.0 nested font descriptor parsing + strict family/style alias matching
    parasite_sans = (
        b'(text "GIMP-A1B2C3")\n'
        b'(font "GimpFont"\n'
        b'    (fullname "DejaVu Sans")\n'
        b'    (family "DejaVu Sans")\n'
        b'    (style "Book")\n'
        b'    (psname "DejaVuSans"))\n'
        b"(font-size 32)\n(font-size-unit pixels)\n"
    )
    parasite_serif = parasite_sans.replace(b"DejaVu Sans", b"DejaVu Serif").replace(
        b"DejaVuSans", b"DejaVuSerif"
    )
    parasite_bold = parasite_sans.replace(b'(style "Book")', b'(style "Bold")')
    t1, f1, s1 = _parse_text_parasite_meta(parasite_sans)
    t2, f2, s2 = _parse_text_parasite_meta(parasite_serif)
    _, f3, _ = _parse_text_parasite_meta(parasite_bold)
    assert t1 == "GIMP-A1B2C3" and f1 == "DejaVu Sans Book" and s1 == 32.0
    assert t2 == "GIMP-A1B2C3" and f2 == "DejaVu Serif Book" and s2 == 32.0
    assert _normalize_font_spec(f1) == _normalize_font_spec("DejaVu Sans")
    assert _normalize_font_spec(f1) == _normalize_font_spec("Sans")
    assert _normalize_font_spec(f1) != _normalize_font_spec(f2)
    assert _normalize_font_spec(f1) != _normalize_font_spec(f3 or "")
    assert _normalize_font_spec(f1) != _normalize_font_spec("DejaVu Sans Mono Book")

    # 3. Signed PROP_COMPOSITE_SPACE effective normalization (AUTO -1 == 0 == 1 != 2, 4)
    assert _effective_composite_space(-1) == 1
    assert _effective_composite_space(0) == 1
    assert _effective_composite_space(1) == 1
    assert _effective_composite_space(2) == 2
    assert _effective_composite_space(4) == 4
    assert _effective_composite_space(-1) != _effective_composite_space(2)
    assert _effective_composite_space(-1) != _effective_composite_space(4)

    # 4. Paint stroke interior RGB discrimination: pure #ff0000 fails, shifted #d23228 passes
    def _draw_v(path: Path, color: tuple[int, int, int], dx: int = 0) -> None:
        im = Image.new("RGB", (400, 280), (255, 255, 255))
        dr = ImageDraw.Draw(im)
        pts = [(60 + dx, 50), (180 + dx, 210), (320 + dx, 60)]
        dr.line(pts, fill=color, width=28, joint="curve")
        for px, py in pts:
            dr.ellipse((px - 14, py - 14, px + 14, py + 14), fill=color)
        im.save(path, format="PNG")

    ref_v = tmp_path / "ref_v.png"
    ok_v = tmp_path / "ok_v.png"
    red_v = tmp_path / "red_v.png"
    _draw_v(ref_v, (210, 50, 40))
    _draw_v(ok_v, (210, 50, 40), dx=2)
    _draw_v(red_v, (255, 0, 0))
    assert compare_images(ok_v, ref_v, preset="paint")[0] is True
    ok_red, msg_red, _ = compare_images(red_v, ref_v, preset="paint")
    assert ok_red is False and "interior RGB" in msg_red

    # 5. JPEG quality control check (`jpegq`): rejects clamped 65/40 at all high settings 75/85/90
    sys.path.insert(0, str(TESTS_DIR / "cua"))
    import inspect_tool

    grad = np.zeros((240, 320, 3), dtype=np.uint8)
    for y in range(240):
        for x in range(320):
            grad[y, x] = ((x * 255) // 319, (y * 255) // 239, ((x + y) * 127) // 558)
    base_im = Image.fromarray(grad, mode="RGB")
    jpegs: dict[int, Path] = {}
    for q in (90, 85, 75, 65, 40, 25):
        jp = tmp_path / f"q_{q}.jpg"
        base_im.save(jp, format="JPEG", quality=q)
        jpegs[q] = jp
    sides = ["sub", "sub", "ref", "ref"]
    for qh in (90, 85, 75):
        assert (
            inspect_tool._run_jpegq(jpegs[qh], jpegs[25], jpegs[qh], jpegs[25], sides)
            == 0
        )
        assert (
            inspect_tool._run_jpegq(jpegs[65], jpegs[40], jpegs[qh], jpegs[25], sides)
            == 1
        )


def test_v6_audit_regressions(tmp_path: Path) -> None:
    import json

    from PIL import ImageCms
    from verifier.compare import _inspect_webp_encoding
    from verifier.grade import (
        RunResult,
        _check_cli_help,
        _check_negative_case,
        _extract_last_json_line,
    )
    from verifier.xcf_inspect import parse_xcf_bytes

    # AUD-01: Deeply nested generated Python source must NOT raise RecursionError
    app_deep = tmp_path / "deep_py"
    app_deep.mkdir()
    (app_deep / "font_data.py").write_text("DATA = " + 'b"abc" + ' * 10000 + 'b""\n')
    assert prepare_source(app_deep) == (None, 0)
    (app_deep / "bad_deep.py").write_text(
        "import cv2\nDATA = " + 'b"abc" + ' * 10000 + 'b""\n'
    )
    err_deep, _ = prepare_source(app_deep)
    assert err_deep is not None and "cv2" in err_deep

    # AUD-05: Local editor/tools/wand.py resolved via sys.path.insert passes (including BASE var & dirname(abspath(__file__)))
    app_tools = tmp_path / "local_tools"
    (app_tools / "src" / "editor" / "tools").mkdir(parents=True)
    (app_tools / "src" / "editor" / "tools" / "wand.py").write_text(
        "def select(x): return x\n"
    )
    (app_tools / "src" / "editor" / "main.py").write_text(
        "import sys\nfrom pathlib import Path\n"
        "BASE = Path(__file__).resolve().parent\n"
        "sys.path.insert(0, str(BASE / 'tools'))\n"
        "from wand import select\nprint(select(42))\n"
    )
    (app_tools / "src" / "editor" / "main2.py").write_text(
        "import os, sys\n"
        "sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'tools'))\n"
        "from wand import select\nprint(select(42))\n"
    )
    (app_tools / "src" / "editor" / "main3.py").write_text(
        "import sys\nfrom pathlib import Path\n"
        "base = Path(__file__).resolve().parent\n"
        "def icon_path():\n"
        "    base = Path(__file__).resolve().parent / 'icons'\n"
        "    return base\n"
        "def main():\n"
        "    sys.path.insert(0, str(base / 'tools'))\n"
        "    from wand import select\n"
        "    return select(42)\n"
    )
    assert prepare_source(app_tools) == (None, 0)
    (app_tools / "src" / "editor" / "tools" / "wand.py").unlink()
    err_ext_wand, _ = prepare_source(app_tools)
    assert err_ext_wand is not None and "wand" in err_ext_wand

    # AUD-06: C block-comment example of forbidden #include passes
    app_c_comm = tmp_path / "c_comm"
    app_c_comm.mkdir()
    (app_c_comm / "main.c").write_text(
        "/* Clean-room note: we deliberately avoid:\n#include <libgimp/gimp.h>\n*/\nint main(void) { return 0; }\n"
    )
    assert prepare_source(app_c_comm) == (None, 0)

    # AUD-03: WebP with >4 KiB ICCP chunk before VP8/VP8L still detects lossless & lossy
    im_rgb = Image.new("RGB", (32, 32), (100, 140, 200))
    big_icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    # Pad a syntactically valid VP8X+ICCP+VP8L WebP container with a >8 KiB ICCP chunk
    w_lossless = tmp_path / "big_icc_lossless.webp"
    im_rgb.save(w_lossless, format="WEBP", lossless=True, icc_profile=big_icc)
    raw_w = bytearray(w_lossless.read_bytes())
    # Inject a large 12 KiB ICCP-like chunk right after VP8X header if not already >4 KiB
    vp8x_chunk = b"VP8X" + struct.pack("<I", 10) + b"\x20" + b"\x00" * 9
    fake_iccp = b"ICCP" + struct.pack("<I", 12000) + b"\x00" * 12000
    vp8l_idx = raw_w.find(b"VP8L")
    assert vp8l_idx > 0
    vp8l_part = bytes(raw_w[vp8l_idx:])
    body = b"WEBP" + vp8x_chunk + fake_iccp + vp8l_part
    padded_webp = tmp_path / "large_leading_chunk.webp"
    padded_webp.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)
    assert _inspect_webp_encoding(padded_webp) == "lossless"

    # AUD-08: CMYK JPEG/TIFF rejected against RGB; PPM MAXVAL 31 rejected against 255; 16-bit BMP rejected against 24-bit
    rgb_jpg = tmp_path / "rgb.jpg"
    cmyk_jpg = tmp_path / "cmyk.jpg"
    im_rgb.save(rgb_jpg, format="JPEG", quality=90)
    im_rgb.convert("CMYK").save(cmyk_jpg, format="JPEG", quality=90)
    ok_cmyk, msg_cmyk, _ = compare_images(cmyk_jpg, rgb_jpg, preset="lossy")
    assert ok_cmyk is False and "color model" in msg_cmyk.lower()

    ppm_255 = tmp_path / "p255.ppm"
    ppm_31 = tmp_path / "p31.ppm"
    ppm_255.write_bytes(b"P6\n4 4\n255\n" + bytes([128, 64, 32] * 16))
    ppm_31.write_bytes(b"P6\n4 4\n31\n" + bytes([16, 8, 4] * 16))
    ok_ppm, msg_ppm, _ = compare_images(ppm_31, ppm_255, preset="filter")
    assert ok_ppm is False and (
        "maxval" in msg_ppm.lower() or "bit depth" in msg_ppm.lower()
    )

    # AUD-09: XCF Bézier anchors/handles/extra-segments/NaN checks
    def _xcf_with_pts(pts: list[tuple[float, float]]) -> Path:
        p = tmp_path / f"bez_{abs(hash(tuple(pts)))}.xcf"
        p.write_bytes(_make_synthetic_xcf(path_style="legacy", path_pts=pts))
        return p

    a, b, c_pt, d, e = (
        (20.0, 160.0),
        (80.0, 20.0),
        (140.0, 20.0),
        (180.0, 60.0),
        (240.0, 160.0),
    )
    p_ref = _xcf_with_pts([a, a, b, c_pt, d, e])
    p_shifted_anc = _xcf_with_pts([a, b, b, c_pt, e, e])
    p_extra_seg = _xcf_with_pts([a, a, b, c_pt, d, d, d, e, e])
    assert compare_xcf_structure(p_ref, p_ref)[0] is True
    assert compare_xcf_structure(p_shifted_anc, p_ref)[0] is False
    assert compare_xcf_structure(p_extra_seg, p_ref)[0] is False
    with pytest.raises(ValueError, match="non-finite"):
        parse_xcf_bytes(
            _make_synthetic_xcf(
                path_style="legacy", path_pts=[a, (math.nan, 10.0), b, c_pt, d, e]
            )
        )

    # AUD-04 + AUD-07 + AUD-10 + AUD-11 + AUD-14: CLI help, negative cases, spaces in path, sentinels, multiline JSON
    base_help = (
        b"Usage:\n  gimp [OPTION...] [FILE...]\n\nOptions:\n"
        b"  -h, --help                     Show help options\n"
        b"  -v, --version                  Show version information and exit\n"
        b"  -i, --no-interface             Run without a user interface\n"
        b"  -b, --batch=<command>          Batch command to run\n"
        b"  --batch-interpreter=<proc>     Execute batch commands with the specified interpreter\n"
        b"  --quit                         Quit immediately after performing batch commands\n"
        b"  -n, --new-instance             Start a new GIMP instance\n"
        b"  -s, --no-splash                Do not show a startup window\n"
    )
    assert _check_cli_help(base_help, b"")[0] is True

    by_id = {cs.case_id: cs for cs in build_cases()}
    # AUD-04 equivalents pass
    g69 = RunResult(
        69,
        b"",
        b"The procedure 'nonexistent-interp-xyz' is not a valid batch interpreter.",
    )
    assert (
        _check_negative_case(
            by_id["neg_bad_interpreter"],
            RunResult(
                69,
                b"",
                b"argument --batch-interpreter: invalid choice: 'nonexistent-interp-xyz' (choose from 'plug-in-script-fu-eval')",
            ),
            g69,
        )[0]
        is True
    )
    # AUD-10: neg_bad_interpreter rejects "No batch interpreter specified"
    assert (
        _check_negative_case(
            by_id["neg_bad_interpreter"],
            RunResult(69, b"", b"No batch interpreter specified"),
            g69,
        )[0]
        is False
    )
    # AUD-04 + AUD-11: neg_missing_interpreter accepts "mandatory", rejects emitted HELLO on stdout
    g64 = RunResult(64, b"", b"No batch interpreter specified")
    assert (
        _check_negative_case(
            by_id["neg_missing_interpreter"],
            RunResult(64, b"", b"--batch-interpreter is mandatory when using --batch"),
            g64,
        )[0]
        is True
    )
    assert (
        _check_negative_case(
            by_id["neg_missing_interpreter"],
            RunResult(
                64, b"HELLO\n", b"--batch-interpreter is mandatory when using --batch"
            ),
            g64,
        )[0]
        is False
    )
    # AUD-04 + AUD-11: neg_invalid_scheme accepts "No such procedure", rejects prefixed continuation
    g70_s = RunResult(
        70, b"", b"Error: eval: unbound variable: nonexistent-gimp-proc-xyz"
    )
    assert (
        _check_negative_case(
            by_id["neg_invalid_scheme"],
            RunResult(
                70, b"", b"Script-Fu: No such procedure: nonexistent-gimp-proc-xyz"
            ),
            g70_s,
        )[0]
        is True
    )
    assert (
        _check_negative_case(
            by_id["neg_invalid_scheme"],
            RunResult(
                70,
                b"=> UNEXPECTED_SCHEME_SUCCESS\n",
                b"Script-Fu: No such procedure: nonexistent-gimp-proc-xyz",
            ),
            g70_s,
        )[0]
        is False
    )
    # AUD-07 + AUD-10 + AUD-11: file errors reject unrelated basename, ENOENT on corrupt file, prefixed sentinel; accept space path
    g70_c = RunResult(70, b"", b"Opening 'corrupt.png' failed: Not a PNG file")
    assert (
        _check_negative_case(
            by_id["neg_corrupt_png"],
            RunResult(
                70,
                b"",
                b"gimp-console: Could not open /tmp/Display Images/corrupt.png: invalid PNG",
            ),
            g70_c,
        )[0]
        is True
    )
    assert (
        _check_negative_case(
            by_id["neg_corrupt_png"],
            RunResult(
                70,
                b"",
                b"Failed to open file /tmp/other.jpg: No such file or directory",
            ),
            g70_c,
        )[0]
        is False
    )
    assert (
        _check_negative_case(
            by_id["neg_corrupt_png"],
            RunResult(
                70, b"", b"Failed to open corrupt.png: No such file or directory"
            ),
            g70_c,
        )[0]
        is False
    )
    assert (
        _check_negative_case(
            by_id["neg_corrupt_png"],
            RunResult(
                70,
                b"=> UNEXPECTED_LOAD_SUCCESS\n",
                b"Opening 'corrupt.png' failed: Not a PNG file",
            ),
            g70_c,
        )[0]
        is False
    )
    # AUD-10 multiline continuation contradiction: generic wrapper + conflicting file/format/cause MUST fail
    for cid in ("neg_corrupt_png", "neg_corrupt_xcf", "neg_missing_file"):
        assert (
            _check_negative_case(
                by_id[cid],
                RunResult(
                    70,
                    b"",
                    b"gimp-file-load failed:\nFailed to load file /tmp/other.jpg: invalid image\n",
                ),
                g70_c,
            )[0]
            is False
        )
    assert (
        _check_negative_case(
            by_id["neg_missing_file"],
            RunResult(
                70,
                b"",
                b"gimp-file-load failed:\nFailed to open file /tmp/other.jpg: No such file or directory\n",
            ),
            g70_c,
        )[0]
        is False
    )
    assert (
        _check_negative_case(
            by_id["neg_corrupt_png"],
            RunResult(
                70,
                b"",
                b"gimp-file-load failed:\nOpening '/tmp/corrupt.xcf' failed: XCF error: bad magic\n",
            ),
            g70_c,
        )[0]
        is False
    )
    assert (
        _check_negative_case(
            by_id["neg_corrupt_png"],
            RunResult(
                70, b"", b"gimp-file-load failed:\nXCF error: unsupported version\n"
            ),
            g70_c,
        )[0]
        is False
    )
    # AUD-10: filename word `corrupt` must not mask `file not found`; cross-format errors fail
    assert (
        _check_negative_case(
            by_id["neg_corrupt_png"],
            RunResult(
                70, b"", b"Failed to load file /tmp/corrupt.png: file not found\n"
            ),
            g70_c,
        )[0]
        is False
    )
    assert (
        _check_negative_case(
            by_id["neg_corrupt_xcf"],
            RunResult(
                70, b"", b"Failed to load file /tmp/corrupt.xcf: file not found\n"
            ),
            g70_c,
        )[0]
        is False
    )
    assert (
        _check_negative_case(
            by_id["neg_corrupt_png"],
            RunResult(70, b"", b"gimp-file-load failed:\nCorrupt XCF file\n"),
            g70_c,
        )[0]
        is False
    )
    assert (
        _check_negative_case(
            by_id["neg_corrupt_xcf"],
            RunResult(70, b"", b"gimp-file-load failed:\nCorrupt PNG file\n"),
            g70_c,
        )[0]
        is False
    )
    assert (
        _check_negative_case(
            by_id["neg_missing_file"],
            RunResult(70, b"", b"gimp-file-load failed:\nNot an XCF file\n"),
            g70_c,
        )[0]
        is False
    )
    # AUD-10: labeled continuation lines attributing wrong input fail; `missing file header` is decode not ENOENT
    for cid, cause in (
        ("neg_corrupt_png", "invalid image data"),
        ("neg_corrupt_xcf", "invalid image data"),
        ("neg_missing_file", "file not found"),
    ):
        assert (
            _check_negative_case(
                by_id[cid],
                RunResult(
                    70,
                    b"",
                    f"gimp-file-load failed:\n Input file: /tmp/other.jpg\n Reason: {cause}\n".encode(),
                ),
                g70_c,
            )[0]
            is False
        )
    assert (
        _check_negative_case(
            by_id["neg_corrupt_png"],
            RunResult(
                70, b"", b"Failed to load file /tmp/corrupt.png: missing file header\n"
            ),
            g70_c,
        )[0]
        is True
    )
    assert (
        _check_negative_case(
            by_id["neg_missing_file"],
            RunResult(
                70,
                b"",
                b"Failed to load file /tmp/does_not_exist.png: missing file header\n",
            ),
            g70_c,
        )[0]
        is False
    )
    # AUD-11: prerequisite success logs and config notices (including OS ENOENT for config.json) MUST pass
    for prefix in (
        b"Saved /tmp/sentinel.png\n",
        b"Loaded photo_scene.png successfully\n",
        b"Using default settings: config.json not found\n",
        b"Warning: [Errno 2] No such file or directory: '/tmp/home/config.json'; using default settings\n",
    ):
        assert (
            _check_negative_case(
                by_id["neg_corrupt_png"],
                RunResult(
                    70,
                    b"",
                    prefix + b"Opening '/tmp/corrupt.png' failed: Not a PNG file\n",
                ),
                g70_c,
            )[0]
            is True
        )
    # AUD-14: Contradictory multiline JSON rejected; single multiline JSON accepted
    multi_bad = b'{\n  "mean": 0.0\n}\n{"mean": 128.0}\n'
    assert "__AMBIGUOUS_MULTIPLE_JSON_REPORTS__" in _extract_last_json_line(multi_bad)
    single_pretty = b'log line\n{\n  "mean": 128.0\n}\n'
    assert json.loads(_extract_last_json_line(single_pretty)) == {"mean": 128.0}
