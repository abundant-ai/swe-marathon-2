"""Binary structure and payload inspectors for GIMP XCF and Adobe Photoshop PSD files.

Validates multi-layer XCF/PSD semantics directly from the binary file header, property tables,
legacy (`PROP_PATHS`/`PROP_VECTORS`) and modern (`v018+`) path records with full Bézier control
point extraction, decoded layer & mask pixel arrays (uncompressed, RLE, and zlib), PSD additional
layer info (`luni` Unicode names and `lsct`/`lsdk` group dividers), decoded PSD layer channel
streams, and decoded PSD merged composite image data.
"""

from __future__ import annotations

import math
import re
import struct
import zlib
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

MAX_PROJECT_BYTES = 128 << 20  # 128 MiB preflight cap before reading into memory
MAX_PROJECT_PIXELS = 4096 * 4096  # 16 MP sanity cap per canvas/layer
MAX_DECODED_BYTES = (
    128 << 20
)  # 128 MiB cumulative decoded pixel budget per project file

# XCF property type IDs from GIMP's devel-docs/specifications/xcf.txt
PROP_END = 0
PROP_COLORMAP = 1
PROP_ACTIVE_LAYER = 2
PROP_ACTIVE_CHANNEL = 3
PROP_SELECTION = 4
PROP_FLOATING_SELECTION = 5
PROP_OPACITY = 6
PROP_MODE = 7
PROP_VISIBLE = 8
PROP_LINKED = 9
PROP_LOCK_ALPHA = 10
PROP_APPLY_MASK = 11
PROP_EDIT_MASK = 12
PROP_SHOW_MASK = 13
PROP_OFFSETS = 15
PROP_COLOR = 16
PROP_COMPRESSION = 17
PROP_GUIDES = 18
PROP_RESOLUTION = 19
PROP_PARASITES = 21
PROP_UNIT = 22
PROP_PATHS = 23
PROP_VECTORS = 25
PROP_TEXT_LAYER_FLAGS = 26
PROP_GROUP_ITEM = 29
PROP_ITEM_PATH = 30
PROP_FLOAT_OPACITY = 33
PROP_COLOR_TAG = 34
PROP_COMPOSITE_MODE = 35
PROP_COMPOSITE_SPACE = 36
PROP_BLEND_SPACE = 37
PROP_FILTER_REGION = 44
PROP_FILTER_ARGUMENT = 45
PROP_FILTER_CLIP = 46

FILTER_PROP_INT = 1
FILTER_PROP_BOOL = 2
FILTER_PROP_FLOAT = 3
FILTER_PROP_STRING = 4
FILTER_PROP_ENUM = 5
FILTER_PROP_CONFIG = 6
FILTER_PROP_UINT = 7
FILTER_PROP_COLOR = 8


@dataclass(frozen=True)
class XcfEffectInfo:
    name: str
    operation: str
    visible: bool = True
    opacity: float = 1.0
    args: dict[str, int | float | bool | str] = field(default_factory=dict)


@dataclass(frozen=True)
class XcfStrokeInfo:
    closed: bool
    points: tuple[
        tuple[float, float], ...
    ]  # exact ordered finite (x, y) control/anchor coordinates
    segments: tuple[
        tuple[
            tuple[float, float],
            tuple[float, float],
            tuple[float, float],
            tuple[float, float],
        ],
        ...,
    ] = ()  # canonical cubic Bézier segments (P0_anchor, C1_out, C2_in, P3_anchor)


@dataclass(frozen=True)
class XcfPathInfo:
    name: str
    stroke_count: int
    strokes: tuple[XcfStrokeInfo, ...] = ()


@dataclass(frozen=True)
class XcfChannelInfo:
    name: str
    width: int
    height: int
    visible: bool
    opacity: float
    is_selection: bool = False
    has_valid_pixels: bool = True
    pixels: np.ndarray | None = field(default=None, repr=False, compare=False)


@dataclass(frozen=True)
class XcfLayerInfo:
    name: str
    width: int
    height: int
    layer_type: int
    opacity: float  # normalized 0.0..1.0
    mode: int
    visible: bool
    offset_x: int
    offset_y: int
    has_mask: bool
    is_group: bool
    is_text: bool
    apply_mask: bool = True
    composite_space: int = 0  # signed int32: 0=AUTO, <0=AUTO(abs), 1=RGB_LINEAR, 2=RGB_NON_LINEAR, 3=LAB, 4=RGB_PERCEPTUAL
    blend_space: int = 0
    composite_mode: int = 0
    item_path: tuple[int, ...] = ()
    parent_chain: tuple[str, ...] = ()
    has_valid_pixels: bool = True
    mask_has_valid_pixels: bool = True
    pixels: np.ndarray | None = field(
        default=None, repr=False, compare=False
    )  # (H, W, bpp) uint8
    mask_pixels: np.ndarray | None = field(
        default=None, repr=False, compare=False
    )  # (H, W, bpp) uint8
    parasites: tuple[str, ...] = ()
    parasite_data: dict[str, bytes] = field(default_factory=dict)
    text_content: str | None = None
    text_font: str | None = None
    text_size_px: float | None = None
    effects: tuple[XcfEffectInfo, ...] = ()


@dataclass(frozen=True)
class XcfInfo:
    version: int
    width: int
    height: int
    base_type: int  # 0=RGB, 1=Grayscale, 2=Indexed
    precision: int
    compression: int
    resolution_x: float | None
    resolution_y: float | None
    layers: tuple[XcfLayerInfo, ...]
    channel_count: int
    has_guides: bool
    guides: tuple[tuple[int, int], ...]  # sorted (position, orientation)
    has_vectors: bool
    paths: tuple[XcfPathInfo, ...]
    channels: tuple[XcfChannelInfo, ...] = ()
    colormap_colors: int = 0
    colormap: tuple[tuple[int, int, int], ...] = ()
    parasites: tuple[str, ...] = ()
    parasite_data: dict[str, bytes] = field(default_factory=dict)


class _Reader:
    def __init__(self, data: bytes):
        self.data = data
        self.pos = 0
        self.n = len(data)

    def seek(self, pos: int) -> None:
        if pos < 0 or pos > self.n:
            raise ValueError(f"XCF seek out of range: {pos} (len={self.n})")
        self.pos = pos

    def read(self, count: int) -> bytes:
        if count < 0 or self.pos + count > self.n:
            raise ValueError(f"XCF truncated read of {count} bytes at {self.pos}")
        out = self.data[self.pos : self.pos + count]
        self.pos += count
        return out

    def u8(self) -> int:
        return self.read(1)[0]

    def u32(self) -> int:
        return struct.unpack(">I", self.read(4))[0]

    def i32(self) -> int:
        return struct.unpack(">i", self.read(4))[0]

    def u64(self) -> int:
        return struct.unpack(">Q", self.read(8))[0]

    def f32(self) -> float:
        return struct.unpack(">f", self.read(4))[0]

    def offset(self, version: int) -> int:
        return self.u64() if version >= 11 else self.u32()

    def xcf_str(self) -> str:
        length = self.u32()
        if length == 0:
            return ""
        raw = self.read(length)
        if raw.endswith(b"\x00"):
            raw = raw[:-1]
        return raw.decode("utf-8", errors="replace")


def _checked_pt(x: float, y: float) -> tuple[float, float]:
    fx, fy = float(x), float(y)
    if not (math.isfinite(fx) and math.isfinite(fy)):
        raise ValueError(f"non-finite XCF path coordinate: ({fx}, {fy})")
    return (round(fx, 3), round(fy, 3))


def _anchors_to_bezier_segments(
    anchors: list[tuple[tuple[float, float], tuple[float, float], tuple[float, float]]],
    closed: bool,
) -> tuple[
    tuple[
        tuple[float, float],
        tuple[float, float],
        tuple[float, float],
        tuple[float, float],
    ],
    ...,
]:
    """Convert ordered `(in_handle, anchor, out_handle)` triplets into canonical cubic Bézier segments."""
    k = len(anchors)
    if k == 0:
        return ()
    if k == 1:
        in_p, anc_p, out_p = anchors[0]
        return ((anc_p, out_p, in_p, anc_p),)
    segs: list[
        tuple[
            tuple[float, float],
            tuple[float, float],
            tuple[float, float],
            tuple[float, float],
        ]
    ] = []
    limit = k if closed else k - 1
    for idx in range(limit):
        _in0, anc0, out0 = anchors[idx]
        in1, anc1, _out1 = anchors[(idx + 1) % k]
        segs.append((anc0, out0, in1, anc1))
    return tuple(segs)


def _parse_text_parasite_content(raw: bytes) -> str | None:
    """Extract the unescaped text string from a `gimp-text-layer` parasite `(text "...")`."""
    txt = raw.rstrip(b"\x00").decode("utf-8", errors="replace")
    m = re.search(r'\(\s*(?:text|markup)\s+"((?:\\.|[^"\\])*)"\s*\)', txt, re.DOTALL)
    if not m:
        return None
    s = m.group(1)
    # Unescape standard GIMP GimpConfig string escapes
    s = re.sub(
        r"\\(.)",
        lambda mm: {"n": "\n", "t": "\t", "r": "\r"}.get(mm.group(1), mm.group(1)),
        s,
    )
    return s


def _zlib_decompress_bounded(data: bytes, max_bytes: int) -> bytes:
    """Decompress a zlib stream with a strict upper bound BEFORE full allocation."""
    decomp = zlib.decompressobj()
    out = decomp.decompress(data, max_bytes + 1)
    if len(out) > max_bytes:
        raise ValueError(
            f"zlib stream exceeds expected decoded bound ({max_bytes} bytes)"
        )
    if not decomp.eof:
        tail = decomp.flush(max_bytes + 1 - len(out))
        out += tail
        if len(out) > max_bytes:
            raise ValueError(
                f"zlib stream exceeds expected decoded bound ({max_bytes} bytes)"
            )
    return out


def _parse_parasites(payload: bytes) -> dict[str, bytes]:
    out: dict[str, bytes] = {}
    r = _Reader(payload)
    while r.pos < r.n:
        if r.n - r.pos < 12:
            break
        name = r.xcf_str()
        _flags = r.u32()
        size = r.u32()
        val = r.read(size)
        out[name] = val
    return out


def _read_props(r: _Reader) -> list[tuple[int, bytes]]:
    props: list[tuple[int, bytes]] = []
    while True:
        ptype = r.u32()
        plen = r.u32()
        if ptype == PROP_END:
            break
        payload = r.read(plen)
        props.append((ptype, payload))
        if len(props) > 4096:
            raise ValueError("XCF property list exceeded sanity limit")
    return props


def _extract_sexpr_block(s: str, key: str) -> str | None:
    """Extract the balanced S-expression `(<key> ...)` from a GimpConfig text parasite."""
    m = re.search(rf"\(\s*{re.escape(key)}(?=\s)", s)
    if not m:
        return None
    start = m.start()
    depth = 0
    in_str = False
    esc = False
    for idx in range(start, len(s)):
        ch = s[idx]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        else:
            if ch == '"':
                in_str = True
            elif ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    return s[start : idx + 1]
    return None


def _extract_quoted_field(block: str, key: str) -> str | None:
    m = re.search(rf'\(\s*{re.escape(key)}\s+"((?:\\.|[^"\\])*)"\s*\)', block)
    if not m:
        return None
    return re.sub(r"\\(.)", r"\1", m.group(1)).strip()


def _parse_text_parasite_meta(
    raw: bytes,
    res_y: float | None = None,
) -> tuple[str | None, str | None, float | None]:
    """Extract (text_content, font_name, font_size_px) from a GIMP `gimp-text-layer` parasite.

    Supports both legacy flat `(font "DejaVu Sans Book")` and GIMP 3.0 nested
    `(font "GimpFont" (family "DejaVu Sans") (style "Book") (fullname "...") (psname "..."))`.
    """
    text_content = _parse_text_parasite_content(raw)
    if text_content is None:
        return None, None, None
    s = raw.decode("utf-8", errors="replace")
    font_name: str | None = None
    font_block = _extract_sexpr_block(s, "font")
    if font_block is not None:
        m_flat = re.match(
            r'^\(\s*font\s+"((?:\\.|[^"\\])*)"\s*\)$', font_block, re.DOTALL
        )
        if m_flat:
            font_name = re.sub(r"\\(.)", r"\1", m_flat.group(1)).strip()
        else:
            fam = _extract_quoted_field(font_block, "family")
            style = _extract_quoted_field(font_block, "style")
            fullname = _extract_quoted_field(font_block, "fullname")
            psname = _extract_quoted_field(font_block, "psname")
            if fam:
                if style and not fam.lower().endswith(style.lower()):
                    font_name = f"{fam} {style}".strip()
                else:
                    font_name = fam
            elif fullname:
                font_name = fullname
            elif psname:
                font_name = psname
    size_px: float | None = None
    m_size = re.search(r"\(\s*font-size\s+([0-9]+(?:\.[0-9]+)?)\s*\)", s)
    if m_size:
        val = float(m_size.group(1))
        m_unit = re.search(r"\(\s*font-size-unit\s+([a-zA-Z0-9_-]+)\s*\)", s)
        unit = m_unit.group(1).lower() if m_unit else "pixels"
        dpi = res_y if (res_y is not None and res_y > 0) else 72.0
        if unit in ("points", "pt", "point"):
            size_px = val * dpi / 72.0
        elif unit in ("inches", "in", "inch"):
            size_px = val * dpi
        elif unit in ("millimeters", "mm"):
            size_px = val * dpi / 25.4
        else:
            size_px = val
    return text_content, font_name, size_px


def _parse_xcf_effect(r: _Reader, offset: int, version: int) -> XcfEffectInfo | None:
    """Parse one GIMP 3.0+ (XCF v20+) non-destructive layer effect record at `offset`."""
    if offset <= 0 or offset >= r.n:
        return None
    r.seek(offset)
    name = r.xcf_str()
    _icon = r.xcf_str()
    operation = r.xcf_str()
    if version >= 22:
        _op_ver = r.xcf_str()
    eprops = _read_props(r)
    visible = True
    opacity = 1.0
    has_float_op = False
    args: dict[str, int | float | bool | str] = {}
    for pt, pay in eprops:
        if pt == PROP_VISIBLE and len(pay) >= 4:
            visible = struct.unpack(">I", pay[:4])[0] != 0
        elif pt == PROP_FLOAT_OPACITY and len(pay) >= 4:
            opacity = struct.unpack(">f", pay[:4])[0]
            has_float_op = True
        elif pt == PROP_OPACITY and len(pay) >= 4 and not has_float_op:
            opacity = struct.unpack(">I", pay[:4])[0] / 255.0
        elif pt == PROP_FILTER_ARGUMENT and len(pay) >= 8:
            try:
                ar = _Reader(pay)
                arg_name = ar.xcf_str()
                arg_type = ar.u32()
                if arg_type == FILTER_PROP_INT:
                    args[arg_name] = ar.i32()
                elif arg_type == FILTER_PROP_BOOL:
                    args[arg_name] = ar.u32() != 0
                elif arg_type == FILTER_PROP_FLOAT:
                    args[arg_name] = struct.unpack(">f", ar.read(4))[0]
                elif arg_type == FILTER_PROP_STRING:
                    args[arg_name] = ar.xcf_str()
                elif arg_type in (FILTER_PROP_ENUM, FILTER_PROP_UINT):
                    args[arg_name] = ar.u32()
            except (ValueError, struct.error):
                pass
    return XcfEffectInfo(
        name=name,
        operation=operation,
        visible=visible,
        opacity=round(opacity, 4),
        args=args,
    )


def _parse_guides(payload: bytes) -> list[tuple[int, int]]:
    guides: list[tuple[int, int]] = []
    pos = 0
    while pos + 5 <= len(payload):
        coord, orient = struct.unpack_from(">iB", payload, pos)
        guides.append((coord, orient))
        pos += 5
    return sorted(guides)


def _parse_strokes_v1(r: _Reader, num_strokes: int) -> tuple[XcfStrokeInfo, ...]:
    """Parse modern/PROP_VECTORS stroke records into explicit cubic Bézier segments with finite coords."""
    strokes: list[XcfStrokeInfo] = []
    for _ in range(min(num_strokes, 512)):
        _stype = r.u32()
        closed = r.u32() != 0
        num_axes = r.u32()
        num_pts = r.u32()
        if num_axes < 2 or num_axes > 16 or num_pts > 65536:
            raise ValueError(f"invalid XCF stroke axes={num_axes} pts={num_pts}")
        pts: list[tuple[float, float]] = []
        for _ in range(num_pts):
            _ptype = r.u32()
            x = r.f32()
            y = r.f32()
            for _ in range(num_axes - 2):
                r.f32()
            pts.append(_checked_pt(x, y))
        segs: tuple[
            tuple[
                tuple[float, float],
                tuple[float, float],
                tuple[float, float],
                tuple[float, float],
            ],
            ...,
        ] = ()
        if num_pts >= 3 and num_pts % 3 == 0:
            anchors = [(pts[i], pts[i + 1], pts[i + 2]) for i in range(0, num_pts, 3)]
            segs = _anchors_to_bezier_segments(anchors, closed)
        strokes.append(XcfStrokeInfo(closed=closed, points=tuple(pts), segments=segs))
    return tuple(strokes)


def _parse_legacy_vectors(payload: bytes) -> list[XcfPathInfo]:
    """Parse PROP_VECTORS (25) into normalized XcfPathInfo entries with coordinates."""
    out: list[XcfPathInfo] = []
    r = _Reader(payload)
    _ver = r.u32()
    _active_idx = r.u32()
    num_paths = r.u32()
    for _ in range(min(num_paths, 256)):
        name = r.xcf_str()
        _unique_id = r.u32()
        _visible = r.u32()
        _linked = r.u32()
        num_parasites = r.u32()
        num_strokes = r.u32()
        for _ in range(num_parasites):
            _pn = r.xcf_str()
            _pf = r.u32()
            psz = r.u32()
            r.read(psz)
        strokes = _parse_strokes_v1(r, num_strokes)
        out.append(XcfPathInfo(name=name, stroke_count=len(strokes), strokes=strokes))
    return out


def _parse_legacy_paths(payload: bytes) -> list[XcfPathInfo]:
    """Parse legacy PROP_PATHS (23) (versions 1..3) into canonical Bézier segments with explicit roles."""
    out: list[XcfPathInfo] = []
    r = _Reader(payload)
    _last_selected = r.u32()
    num_paths = r.u32()
    for _ in range(min(num_paths, 256)):
        name = r.xcf_str()
        _linked = r.u32()
        _state = r.u8()
        closed = r.u32() != 0
        num_pts = r.u32()
        ver = r.u32()
        if ver >= 2:
            _tattoo = r.u32()
        if ver >= 3:
            _parasite_count = r.u32()  # PROP_PATHS v3 extra u32 field
        raw_typed: list[tuple[int, tuple[float, float]]] = []
        for _ in range(num_pts):
            ptype = r.u32()
            if ver == 1:
                x = float(r.i32())
                y = float(r.i32())
            else:
                x = r.f32()
                y = r.f32()
            raw_typed.append((ptype, _checked_pt(x, y)))

        # Split legacy point list into strokes on ptype==3 (new stroke) and reconstruct only
        # the omitted leading in_handle / trailing out_handle of legacy PROP_PATHS.
        groups: list[list[tuple[int, tuple[float, float]]]] = []
        for ptype, pt in raw_typed:
            if ptype == 3 or not groups:
                groups.append([(1 if ptype == 3 else ptype, pt)])
            else:
                groups[-1].append((ptype, pt))

        strokes: list[XcfStrokeInfo] = []
        for grp in groups:
            pts_only = tuple(pt for _t, pt in grp)
            # Reconstruct anchors: [anc0, out0, in1, anc1, out1, in2, anc2, ...] (+ trailing out_last, in0 if closed)
            anc_idx = [idx for idx, (t, _pt) in enumerate(grp) if t == 1]
            segs: tuple[
                tuple[
                    tuple[float, float],
                    tuple[float, float],
                    tuple[float, float],
                    tuple[float, float],
                ],
                ...,
            ] = ()
            if anc_idx:
                anchors: list[
                    tuple[tuple[float, float], tuple[float, float], tuple[float, float]]
                ] = []
                for pos_i, ai in enumerate(anc_idx):
                    anc_pt = grp[ai][1]
                    if ai > 0 and grp[ai - 1][0] == 2:
                        in_pt = grp[ai - 1][1]
                    elif (
                        closed
                        and pos_i == 0
                        and grp[-1][0] == 2
                        and len(grp) - 1 > anc_idx[-1]
                    ):
                        in_pt = grp[-1][1]
                    else:
                        in_pt = anc_pt
                    if ai + 1 < len(grp) and grp[ai + 1][0] == 2:
                        out_pt = grp[ai + 1][1]
                    else:
                        out_pt = anc_pt
                    anchors.append((in_pt, anc_pt, out_pt))
                segs = _anchors_to_bezier_segments(anchors, closed)
            strokes.append(XcfStrokeInfo(closed=closed, points=pts_only, segments=segs))
        out.append(
            XcfPathInfo(name=name, stroke_count=len(strokes), strokes=tuple(strokes))
        )
    return out


def _parse_modern_path_record(r: _Reader, offset: int) -> XcfPathInfo:
    """Parse an XCF v018+ standalone path record at `offset` (name, record_size, props, ver, strokes)."""
    r.seek(offset)
    name = r.xcf_str()
    record_size = r.u32()
    rec_start = r.pos
    rec_end = rec_start + record_size
    if rec_end > r.n:
        raise ValueError(f"XCF v018+ path record exceeds EOF ({rec_end} > {r.n})")
    sub = _Reader(r.data[rec_start:rec_end])
    _props = _read_props(sub)
    _path_ver = sub.u32()
    num_strokes = sub.u32()
    strokes = _parse_strokes_v1(sub, num_strokes)
    return XcfPathInfo(name=name, stroke_count=len(strokes), strokes=strokes)


def _decode_rle_tile(
    data: bytes, start: int, end: int, n_pixels: int, bpp: int
) -> bytes | None:
    """Decode one RLE-compressed XCF tile into interleaved raw pixel bytes, or None on corruption."""
    pos = start
    planes: list[bytes] = []
    for _ in range(bpp):
        plane = bytearray()
        remaining = n_pixels
        while remaining > 0:
            if pos >= end:
                return None
            opcode = data[pos]
            pos += 1
            if opcode < 128:
                run = opcode + 1
                if opcode == 127:
                    if pos + 2 > end:
                        return None
                    run = struct.unpack_from(">H", data, pos)[0]
                    pos += 2
                if run <= 0 or run > remaining or pos >= end:
                    return None
                plane.extend(bytes([data[pos]]) * run)
                pos += 1
                remaining -= run
            else:
                lit = 256 - opcode
                if opcode == 128:
                    if pos + 2 > end:
                        return None
                    lit = struct.unpack_from(">H", data, pos)[0]
                    pos += 2
                if lit <= 0 or lit > remaining or pos + lit > end:
                    return None
                plane.extend(data[pos : pos + lit])
                pos += lit
                remaining -= lit
        planes.append(bytes(plane))
    if bpp == 1:
        return planes[0]
    arr = np.stack([np.frombuffer(p, dtype=np.uint8) for p in planes], axis=1)
    return arr.tobytes()


def _decode_hierarchy(
    r: _Reader,
    hier_off: int,
    version: int,
    expected_w: int,
    expected_h: int,
    compression: int,
) -> tuple[bool, np.ndarray | None]:
    """Validate and decode an XCF layer/mask pixel hierarchy into a (H, W, bpp) uint8 array."""
    if hier_off <= 0 or hier_off >= r.n:
        return False, None
    try:
        r.seek(hier_off)
        hw = r.u32()
        hh = r.u32()
        bpp = r.u32()
        if hw != expected_w or hh != expected_h or bpp <= 0 or bpp > 64:
            return False, None
        lvl0 = r.offset(version)
        if lvl0 <= 0 or lvl0 >= r.n:
            return False, None
        r.seek(lvl0)
        lw = r.u32()
        lh = r.u32()
        if lw != expected_w or lh != expected_h:
            return False, None
        tiles_x = max(1, math.ceil(lw / 64))
        tiles_y = max(1, math.ceil(lh / 64))
        expected_tiles = tiles_x * tiles_y
        tile_offsets: list[int] = []
        while True:
            toff = r.offset(version)
            if toff == 0:
                break
            if toff < 0 or toff >= r.n:
                return False, None
            tile_offsets.append(toff)
            if len(tile_offsets) > expected_tiles + 4:
                return False, None
        if len(tile_offsets) != expected_tiles:
            return False, None

        # Only materialize full numpy array for reasonable sizes (<= 16 MP)
        img = (
            np.zeros((lh, lw, bpp), dtype=np.uint8)
            if (lw * lh <= 4096 * 4096 and lw > 0 and lh > 0)
            else None
        )
        for idx, toff in enumerate(tile_offsets):
            ty, tx = divmod(idx, tiles_x)
            tw = min(64, lw - tx * 64)
            th = min(64, lh - ty * 64)
            n_pixels = tw * th
            raw_size = n_pixels * bpp
            next_off = tile_offsets[idx + 1] if idx + 1 < len(tile_offsets) else r.n
            if next_off <= toff:
                next_off = r.n
            if compression == 0:
                if toff + raw_size > r.n:
                    return False, None
                tile_bytes = r.data[toff : toff + raw_size]
            elif compression == 1:
                tile_bytes = _decode_rle_tile(
                    r.data,
                    toff,
                    min(r.n, max(next_off, toff + raw_size * 2 + 16)),
                    n_pixels,
                    bpp,
                )
                if tile_bytes is None:
                    return False, None
            elif compression == 2:
                try:
                    decomp = zlib.decompressobj()
                    tile_bytes = decomp.decompress(
                        r.data[toff : min(r.n, next_off + 64)], raw_size + 1
                    )
                    if len(tile_bytes) != raw_size:
                        return False, None
                except zlib.error:
                    return False, None
            else:
                return False, None
            if img is not None:
                tile_arr = np.frombuffer(tile_bytes, dtype=np.uint8).reshape(
                    (th, tw, bpp)
                )
                img[ty * 64 : ty * 64 + th, tx * 64 : tx * 64 + tw, :] = tile_arr
        return True, img
    except ValueError:
        return False, None


def parse_xcf_bytes(data: bytes) -> XcfInfo:
    """Parse XCF binary structure, paths (legacy and v018+), metadata, and decoded layer/mask pixels."""
    if len(data) > MAX_PROJECT_BYTES:
        raise ValueError(f"XCF exceeds {MAX_PROJECT_BYTES} bytes")
    if len(data) < 26 or not data.startswith(b"gimp xcf "):
        raise ValueError("not an XCF file (invalid magic)")
    ver_tag = data[9:13]
    if ver_tag == b"file":
        version = 0
    elif ver_tag.startswith(b"v") and ver_tag[1:].isdigit():
        version = int(ver_tag[1:].decode("ascii"))
    else:
        raise ValueError(f"unrecognized XCF version tag: {ver_tag!r}")
    if data[13:14] != b"\x00":
        raise ValueError("missing NUL terminator after XCF version tag")

    r = _Reader(data)
    r.seek(14)
    width = r.u32()
    height = r.u32()
    if width == 0 or height == 0 or width * height > MAX_PROJECT_PIXELS:
        raise ValueError(
            f"XCF canvas dimensions {width}x{height} out of supported range"
        )
    base_type = r.u32()
    precision = r.u32() if version >= 4 else 150

    img_props = _read_props(r)
    compression = 0
    res_x: float | None = None
    res_y: float | None = None
    guides: list[tuple[int, int]] = []
    paths: list[XcfPathInfo] = []
    img_parasites: dict[str, bytes] = {}
    colormap_colors = 0
    colormap: tuple[tuple[int, int, int], ...] = ()
    for ptype, payload in img_props:
        if ptype == PROP_COMPRESSION and len(payload) >= 1:
            compression = payload[0]
        elif ptype == PROP_COLORMAP and len(payload) >= 4:
            colormap_colors = struct.unpack(">I", payload[:4])[0]
            if colormap_colors > 256 or len(payload) < 4 + 3 * colormap_colors:
                raise ValueError(
                    f"invalid or truncated XCF colormap ({colormap_colors} colors)"
                )
            colormap = tuple(
                (payload[4 + 3 * ci], payload[4 + 3 * ci + 1], payload[4 + 3 * ci + 2])
                for ci in range(colormap_colors)
            )
        elif ptype == PROP_RESOLUTION and len(payload) >= 8:
            res_x, res_y = struct.unpack(">ff", payload[:8])
        elif ptype == PROP_GUIDES and len(payload) >= 5:
            guides.extend(_parse_guides(payload))
        elif ptype == PROP_VECTORS and len(payload) > 0:
            paths.extend(_parse_legacy_vectors(payload))
        elif ptype == PROP_PATHS and len(payload) > 0:
            paths.extend(_parse_legacy_paths(payload))
        elif ptype == PROP_PARASITES:
            img_parasites.update(_parse_parasites(payload))

    layer_offsets: list[int] = []
    while True:
        off = r.offset(version)
        if off == 0:
            break
        layer_offsets.append(off)
        if len(layer_offsets) > 2048:
            raise ValueError("XCF layer pointer list exceeded sanity limit")

    channel_offsets: list[int] = []
    while True:
        off = r.offset(version)
        if off == 0:
            break
        channel_offsets.append(off)
        if len(channel_offsets) > 2048:
            raise ValueError("XCF channel pointer list exceeded sanity limit")

    # Modern XCF v018+ stores a standalone path pointer table right after channel pointers.
    # Never swallow parse errors silently: malformed path records raise ValueError.
    if version >= 18:
        path_offsets: list[int] = []
        while r.pos + (8 if version >= 11 else 4) <= r.n:
            poff = r.offset(version)
            if poff == 0:
                break
            if poff < 0 or poff >= r.n:
                raise ValueError(f"XCF v018+ path offset out of bounds: {poff}")
            path_offsets.append(poff)
            if len(path_offsets) > 512:
                raise ValueError("XCF path pointer list exceeded sanity limit")
        for poff in path_offsets:
            paths.append(_parse_modern_path_record(r, poff))

    layers: list[XcfLayerInfo] = []
    decoded_budget = 0
    path_to_meta: dict[tuple[int, ...], tuple[str, tuple[str, ...], bool]] = {}
    next_top_idx = 0
    for off in layer_offsets:
        r.seek(off)
        lw = r.u32()
        lh = r.u32()
        if lw * lh > MAX_PROJECT_PIXELS:
            raise ValueError(f"XCF layer dimensions {lw}x{lh} exceed pixel limit")
        ltype = r.u32()
        lname = r.xcf_str()
        lprops = _read_props(r)
        hier_off = r.offset(version)
        mask_off = r.offset(version)
        effect_offsets: list[int] = []
        if version >= 20:
            while r.pos + (8 if version >= 11 else 4) <= r.n:
                eoff = r.offset(version)
                if eoff == 0:
                    break
                effect_offsets.append(eoff)
                if len(effect_offsets) > 128:
                    raise ValueError("XCF layer effect list exceeded sanity limit")

        opacity = 1.0
        has_float_opacity = False
        mode = 0
        visible = True
        apply_mask = True
        composite_space = 0
        blend_space = 0
        composite_mode = 0
        ox, oy = 0, 0
        is_group = False
        has_text_parasite = False
        text_content: str | None = None
        text_font: str | None = None
        text_size_px: float | None = None
        raw_item_path: tuple[int, ...] = ()
        lparasites: dict[str, bytes] = {}
        for ptype, payload in lprops:
            if ptype == PROP_FLOAT_OPACITY and len(payload) >= 4:
                opacity = struct.unpack(">f", payload[:4])[0]
                has_float_opacity = True
            elif ptype == PROP_OPACITY and len(payload) >= 4 and not has_float_opacity:
                opacity = struct.unpack(">I", payload[:4])[0] / 255.0
            elif ptype == PROP_MODE and len(payload) >= 4:
                mode = struct.unpack(">I", payload[:4])[0]
            elif ptype == PROP_VISIBLE and len(payload) >= 4:
                visible = struct.unpack(">I", payload[:4])[0] != 0
            elif ptype == PROP_APPLY_MASK and len(payload) >= 4:
                apply_mask = struct.unpack(">I", payload[:4])[0] != 0
            elif ptype == PROP_COMPOSITE_SPACE and len(payload) >= 4:
                composite_space = struct.unpack(">i", payload[:4])[0]
            elif ptype == PROP_BLEND_SPACE and len(payload) >= 4:
                blend_space = struct.unpack(">i", payload[:4])[0]
            elif ptype == PROP_COMPOSITE_MODE and len(payload) >= 4:
                composite_mode = struct.unpack(">i", payload[:4])[0]
            elif ptype == PROP_OFFSETS and len(payload) >= 8:
                ox, oy = struct.unpack(">ii", payload[:8])
            elif ptype == PROP_GROUP_ITEM:
                is_group = True
            elif (
                ptype == PROP_ITEM_PATH and len(payload) >= 4 and len(payload) % 4 == 0
            ):
                raw_item_path = tuple(struct.unpack(f">{len(payload) // 4}I", payload))
            elif ptype == PROP_TEXT_LAYER_FLAGS:
                # Bare flags without a `gimp-text-layer` parasite do NOT make a layer editable text.
                pass
            elif ptype == PROP_PARASITES:
                parsed_p = _parse_parasites(payload)
                lparasites.update(parsed_p)
                if "gimp-text-layer" in parsed_p:
                    parsed_txt, parsed_font, parsed_sz = _parse_text_parasite_meta(
                        parsed_p["gimp-text-layer"], res_y=res_y
                    )
                    if parsed_txt is not None:
                        has_text_parasite = True
                        text_content = parsed_txt
                        text_font = parsed_font
                        text_size_px = parsed_sz
        is_text = has_text_parasite

        # Normalize XCF layer tree parentage from PROP_ITEM_PATH (ID/offset independent)
        if not raw_item_path:
            eff_path = (next_top_idx,)
            next_top_idx += 1
            parent_chain: tuple[str, ...] = ()
        elif len(raw_item_path) == 1:
            eff_path = raw_item_path
            next_top_idx = max(next_top_idx, raw_item_path[0] + 1)
            parent_chain = ()
        else:
            eff_path = raw_item_path
            p_meta = path_to_meta.get(raw_item_path[:-1])
            if p_meta is None or not p_meta[2]:
                raise ValueError(
                    f"XCF layer {lname!r} has PROP_ITEM_PATH {raw_item_path} without matching ancestor group"
                )
            parent_chain = (*p_meta[1], p_meta[0])
        path_to_meta[eff_path] = (lname, parent_chain, is_group)

        if is_group:
            has_valid_pixels, layer_pix = True, None
        else:
            has_valid_pixels, layer_pix = _decode_hierarchy(
                r, hier_off, version, lw, lh, compression
            )
            if layer_pix is not None:
                decoded_budget += layer_pix.nbytes
                if decoded_budget > MAX_DECODED_BYTES:
                    raise ValueError(
                        f"XCF decoded pixel memory exceeds {MAX_DECODED_BYTES} bytes"
                    )

        mask_valid = True
        mask_pix: np.ndarray | None = None
        if mask_off != 0:
            if mask_off < 0 or mask_off >= r.n:
                mask_valid = False
            else:
                try:
                    r.seek(mask_off)
                    mw = r.u32()
                    mh = r.u32()
                    if mw * mh > MAX_PROJECT_PIXELS:
                        raise ValueError(
                            f"XCF mask dimensions {mw}x{mh} exceed pixel limit"
                        )
                    _mname = r.xcf_str()
                    _mprops = _read_props(r)
                    m_hier = r.offset(version)
                    mask_valid, mask_pix = _decode_hierarchy(
                        r, m_hier, version, mw, mh, compression
                    )
                    if mask_pix is not None:
                        decoded_budget += mask_pix.nbytes
                        if decoded_budget > MAX_DECODED_BYTES:
                            raise ValueError(
                                f"XCF decoded pixel memory exceeds {MAX_DECODED_BYTES} bytes"
                            )
                except ValueError as exc:
                    if "exceed" in str(exc):
                        raise
                    mask_valid = False

        parsed_effects: list[XcfEffectInfo] = []
        for eoff in effect_offsets:
            try:
                ef = _parse_xcf_effect(r, eoff, version)
                if ef is not None:
                    parsed_effects.append(ef)
            except (ValueError, struct.error):
                pass

        layers.append(
            XcfLayerInfo(
                name=lname,
                width=lw,
                height=lh,
                layer_type=ltype,
                opacity=round(opacity, 4),
                mode=mode,
                visible=visible,
                offset_x=ox,
                offset_y=oy,
                has_mask=mask_off != 0,
                is_group=is_group,
                is_text=is_text,
                apply_mask=apply_mask,
                composite_space=composite_space,
                blend_space=blend_space,
                composite_mode=composite_mode,
                item_path=eff_path,
                parent_chain=parent_chain,
                has_valid_pixels=has_valid_pixels,
                mask_has_valid_pixels=mask_valid,
                pixels=layer_pix,
                mask_pixels=mask_pix,
                parasites=tuple(sorted(lparasites)),
                parasite_data=lparasites,
                text_content=text_content,
                text_font=text_font,
                text_size_px=text_size_px,
                effects=tuple(parsed_effects),
            )
        )

    parsed_channels: list[XcfChannelInfo] = []
    for coff in channel_offsets:
        if coff <= 0 or coff >= r.n:
            raise ValueError(f"XCF channel offset out of bounds: {coff}")
        r.seek(coff)
        cw = r.u32()
        ch_h = r.u32()
        if cw * ch_h > MAX_PROJECT_PIXELS:
            raise ValueError(f"XCF channel dimensions {cw}x{ch_h} exceed pixel limit")
        cname = r.xcf_str()
        cprops = _read_props(r)
        c_hier = r.offset(version)
        c_visible = True
        c_opacity = 1.0
        c_has_float_op = False
        c_is_sel = False
        for ptype, payload in cprops:
            if ptype == PROP_VISIBLE and len(payload) >= 4:
                c_visible = struct.unpack(">I", payload[:4])[0] != 0
            elif ptype == PROP_FLOAT_OPACITY and len(payload) >= 4:
                c_opacity = struct.unpack(">f", payload[:4])[0]
                c_has_float_op = True
            elif ptype == PROP_OPACITY and len(payload) >= 4 and not c_has_float_op:
                c_opacity = struct.unpack(">I", payload[:4])[0] / 255.0
            elif ptype == PROP_SELECTION:
                c_is_sel = True
        c_valid, c_pix = _decode_hierarchy(r, c_hier, version, cw, ch_h, compression)
        if c_pix is not None:
            decoded_budget += c_pix.nbytes
            if decoded_budget > MAX_DECODED_BYTES:
                raise ValueError(
                    f"XCF decoded pixel memory exceeds {MAX_DECODED_BYTES} bytes"
                )
        parsed_channels.append(
            XcfChannelInfo(
                name=cname,
                width=cw,
                height=ch_h,
                visible=c_visible,
                opacity=round(c_opacity, 4),
                is_selection=c_is_sel,
                has_valid_pixels=c_valid,
                pixels=c_pix,
            )
        )

    return XcfInfo(
        version=version,
        width=width,
        height=height,
        base_type=base_type,
        precision=precision,
        compression=compression,
        resolution_x=res_x,
        resolution_y=res_y,
        layers=tuple(layers),
        channel_count=len(parsed_channels),
        has_guides=bool(guides),
        guides=tuple(sorted(guides)),
        has_vectors=bool(paths),
        paths=tuple(paths),
        channels=tuple(parsed_channels),
        colormap_colors=colormap_colors,
        colormap=colormap,
        parasites=tuple(sorted(img_parasites)),
        parasite_data=img_parasites,
    )


def parse_xcf(path: Path) -> XcfInfo:
    """Read and parse an XCF file from disk with size preflight."""
    st = path.stat()
    if st.st_size > MAX_PROJECT_BYTES:
        raise ValueError(f"XCF exceeds {MAX_PROJECT_BYTES} bytes ({st.st_size})")
    return parse_xcf_bytes(path.read_bytes())


@dataclass(frozen=True)
class PsdLayerInfo:
    name: str
    legacy_name: str
    top: int
    left: int
    bottom: int
    right: int
    blend_key: str
    opacity: int
    visible: bool
    group_role: str  # "layer", "group_open", "group_close"
    channel_data_bytes: int
    has_mask: bool
    channels: dict[int, np.ndarray] = field(
        default_factory=dict, repr=False, compare=False
    )


@dataclass(frozen=True)
class PsdInfo:
    version: int
    channels: int
    height: int
    width: int
    depth: int
    color_mode: int
    layers: tuple[PsdLayerInfo, ...]
    has_merged_image: bool
    resolution_x: float | None = None
    resolution_y: float | None = None
    guides: tuple[tuple[int, int], ...] = ()
    icc_profile: bytes | None = field(default=None, repr=False, compare=False)
    merged_image: np.ndarray | None = field(default=None, repr=False, compare=False)


def _decode_packbits_row(
    data: bytes, start: int, length: int, expected_out: int
) -> bytes:
    """Decode one PackBits RLE scanline and enforce exact output byte count."""
    end = start + length
    if end > len(data):
        raise ValueError("PSD PackBits row exceeds EOF")
    out = bytearray()
    pos = start
    while pos < end:
        n = data[pos]
        pos += 1
        if n < 128:
            cnt = n + 1
            if pos + cnt > end:
                raise ValueError("PSD PackBits literal exceeds row bounds")
            out.extend(data[pos : pos + cnt])
            pos += cnt
        elif n > 128:
            cnt = 257 - n
            if pos >= end:
                raise ValueError("PSD PackBits run exceeds row bounds")
            out.extend(bytes([data[pos]]) * cnt)
            pos += 1
        # n == 128 is a no-op
    if len(out) != expected_out:
        raise ValueError(
            f"PSD PackBits row decoded {len(out)} bytes, expected {expected_out}"
        )
    return bytes(out)


def _unpredict_psd_plane(raw: bytes, width: int, height: int, depth: int) -> bytes:
    """Reverse horizontal delta prediction (PSD compression=3) for one channel plane."""
    if width <= 0 or height <= 0:
        return raw
    if depth == 8:
        arr = np.frombuffer(raw, dtype=np.uint8).reshape((height, width))
        return np.cumsum(arr, axis=1, dtype=np.uint8).tobytes()
    if depth == 16:
        arr = np.frombuffer(raw, dtype=">u2").reshape((height, width))
        return np.cumsum(arr, axis=1, dtype=np.uint16).astype(">u2").tobytes()
    return raw


def _decode_psd_plane(
    data: bytes,
    start: int,
    length: int,
    width: int,
    height: int,
    depth: int,
    version: int,
) -> bytes:
    """Decode one PSD channel plane (0=raw, 1=RLE, 2=ZIP, 3=ZIP with horizontal prediction)."""
    if length < 2 or start + length > len(data):
        raise ValueError("PSD channel block truncated")
    comp = struct.unpack_from(">H", data, start)[0]
    row_bytes = (width * depth + 7) // 8
    expected_total = row_bytes * height
    if expected_total == 0:
        return b""
    p = start + 2
    end = start + length
    if comp == 0:
        if p + expected_total > end:
            raise ValueError(
                f"PSD raw channel truncated (need {expected_total}, have {end - p})"
            )
        return data[p : p + expected_total]
    if comp == 1:
        cnt_fmt, cnt_sz = (">I", 4) if version == 2 else (">H", 2)
        if p + height * cnt_sz > end:
            raise ValueError("PSD RLE row length table truncated")
        row_lens = [
            struct.unpack_from(cnt_fmt, data, p + i * cnt_sz)[0] for i in range(height)
        ]
        p += height * cnt_sz
        out = bytearray()
        for rlen in row_lens:
            out.extend(_decode_packbits_row(data, p, rlen, row_bytes))
            p += rlen
        return bytes(out)
    if comp in (2, 3):
        try:
            raw = _zlib_decompress_bounded(data[p:end], expected_total)
        except (zlib.error, ValueError) as exc:
            raise ValueError(f"PSD ZIP channel corrupt: {exc}") from exc
        if len(raw) != expected_total:
            raise ValueError(f"PSD ZIP channel decoded {len(raw)} != {expected_total}")
        if comp == 3:
            return _unpredict_psd_plane(raw, width, height, depth)
        return raw
    raise ValueError(f"PSD unsupported channel compression: {comp}")


def _decode_psd_merged(
    data: bytes,
    start: int,
    width: int,
    height: int,
    channels: int,
    depth: int,
    version: int,
) -> np.ndarray:
    """Independently decode the PSD trailing merged composite Image Data Section."""
    if start + 2 > len(data):
        raise ValueError("PSD missing merged image data section")
    comp = struct.unpack_from(">H", data, start)[0]
    if depth not in (8, 16) or channels < 1 or channels > 16:
        raise ValueError(f"PSD unsupported merged depth={depth} channels={channels}")
    bps = depth // 8
    row_bytes = width * bps
    expected_plane = row_bytes * height
    p = start + 2
    planes: list[bytes] = []
    if comp == 0:
        need = expected_plane * channels
        if p + need > len(data):
            raise ValueError(
                f"PSD raw merged image truncated (need {need} bytes, have {len(data) - p})"
            )
        for c in range(channels):
            planes.append(data[p + c * expected_plane : p + (c + 1) * expected_plane])
    elif comp == 1:
        cnt_fmt, cnt_sz = (">I", 4) if version == 2 else (">H", 2)
        n_rows = height * channels
        if p + n_rows * cnt_sz > len(data):
            raise ValueError("PSD RLE merged row table truncated")
        row_lens = [
            struct.unpack_from(cnt_fmt, data, p + i * cnt_sz)[0] for i in range(n_rows)
        ]
        p += n_rows * cnt_sz
        for c in range(channels):
            plane = bytearray()
            for y in range(height):
                rlen = row_lens[c * height + y]
                plane.extend(_decode_packbits_row(data, p, rlen, row_bytes))
                p += rlen
            planes.append(bytes(plane))
    elif comp in (2, 3):
        try:
            raw = _zlib_decompress_bounded(data[p:], expected_plane * channels)
        except (zlib.error, ValueError) as exc:
            raise ValueError(f"PSD ZIP merged image corrupt: {exc}") from exc
        if len(raw) != expected_plane * channels:
            raise ValueError(
                f"PSD ZIP merged image length {len(raw)} != {expected_plane * channels}"
            )
        for c in range(channels):
            plane = raw[c * expected_plane : (c + 1) * expected_plane]
            if comp == 3:
                plane = _unpredict_psd_plane(plane, width, height, depth)
            planes.append(plane)
    else:
        raise ValueError(f"PSD invalid merged image compression: {comp}")

    dtype = ">u2" if depth == 16 else np.uint8
    arrs = [np.frombuffer(pl, dtype=dtype).reshape((height, width)) for pl in planes]
    stacked = np.stack(arrs, axis=2)
    if depth == 16:
        stacked = (stacked >> 8).astype(np.uint8)
    return stacked


def _parse_psd_additional_info(
    data: bytes, start: int, end: int, version: int
) -> tuple[str | None, str]:
    """Parse PSD Additional Layer Information blocks (`luni`, `lsct`/`lsdk`)."""
    luni_name: str | None = None
    group_role = "layer"
    pos = start
    long_len_keys = {
        b"LMsk",
        b"Lr16",
        b"Lr32",
        b"Layr",
        b"Mt16",
        b"Mt32",
        b"Mtrn",
        b"Alph",
        b"FMsk",
        b"lnk2",
        b"FEid",
        b"FXid",
        b"PxSD",
    }
    while pos + 12 <= end:
        sig = data[pos : pos + 4]
        if sig not in (b"8BIM", b"8B64"):
            break
        key = data[pos + 4 : pos + 8]
        pos += 8
        if version == 2 and key in long_len_keys:
            if pos + 8 > end:
                break
            blen = struct.unpack_from(">Q", data, pos)[0]
            pos += 8
        else:
            blen = struct.unpack_from(">I", data, pos)[0]
            pos += 4
        if pos + blen > end:
            break
        payload = data[pos : pos + blen]
        if key == b"luni" and len(payload) >= 4:
            n_chars = struct.unpack_from(">I", payload, 0)[0]
            if 4 + n_chars * 2 <= len(payload):
                decoded = (
                    payload[4 : 4 + n_chars * 2]
                    .decode("utf-16-be", errors="replace")
                    .rstrip("\x00")
                )
                if decoded:
                    luni_name = decoded
        elif key in (b"lsct", b"lsdk") and len(payload) >= 4:
            div_type = struct.unpack_from(">I", payload, 0)[0]
            if div_type in (1, 2):
                group_role = "group_open"
            elif div_type == 3:
                group_role = "group_close"
        pad = blen + (blen % 2)
        if pos + pad <= end and data[pos + pad : pos + pad + 4] in (b"8BIM", b"8B64"):
            pos += pad
        elif pos + ((blen + 3) & ~3) <= end:
            pos += (blen + 3) & ~3
        else:
            pos += blen
    return luni_name, group_role


def parse_psd_bytes(data: bytes) -> PsdInfo:
    """Strictly parse PSD/PSB header, layers (`luni`/`lsct`), decoded channels, and decoded merged image."""
    if len(data) > MAX_PROJECT_BYTES:
        raise ValueError(f"PSD exceeds {MAX_PROJECT_BYTES} bytes")
    if len(data) < 26 or data[:4] != b"8BPS":
        raise ValueError("not a PSD file (invalid 8BPS magic)")
    version = struct.unpack(">H", data[4:6])[0]
    if version not in (1, 2):
        raise ValueError(f"unsupported PSD version: {version}")
    channels, height, width, depth, color_mode = struct.unpack(">HIIHH", data[12:26])
    if (
        width == 0
        or height == 0
        or width * height > MAX_PROJECT_PIXELS
        or channels == 0
        or channels > 56
    ):
        raise ValueError(
            f"PSD dimensions/channels ({width}x{height}x{channels}) out of supported range"
        )
    pos = 26

    if pos + 4 > len(data):
        raise ValueError("PSD truncated at color mode data")
    cm_len = struct.unpack(">I", data[pos : pos + 4])[0]
    pos += 4 + cm_len
    if pos > len(data):
        raise ValueError("PSD color mode data exceeds EOF")

    if pos + 4 > len(data):
        raise ValueError("PSD truncated at image resources")
    res_len = struct.unpack(">I", data[pos : pos + 4])[0]
    res_start = pos + 4
    res_end = res_start + res_len
    if res_end > len(data):
        raise ValueError("PSD image resources exceed EOF")

    # Parse PSD Image Resources: ID 1005 (ResolutionInfo), ID 1032 (Grid & Guides), ID 1039 (ICC Profile)
    psd_res_x: float | None = None
    psd_res_y: float | None = None
    psd_guides: list[tuple[int, int]] = []
    psd_icc: bytes | None = None
    rpos = res_start
    while rpos + 12 <= res_end:
        if data[rpos : rpos + 4] != b"8BIM":
            break
        res_id = struct.unpack_from(">H", data, rpos + 4)[0]
        rpos += 6
        if rpos >= res_end:
            break
        nlen = data[rpos]
        rpos += 1 + nlen
        if (1 + nlen) % 2:
            rpos += 1
        if rpos + 4 > res_end:
            break
        dlen = struct.unpack_from(">I", data, rpos)[0]
        rpos += 4
        if rpos + dlen > res_end:
            break
        if res_id == 1005 and dlen >= 16:
            h_raw, h_unit, _w_unit, v_raw, v_unit, _h_unit = struct.unpack_from(
                ">IHH IHH", data, rpos
            )
            hx = h_raw / 65536.0
            vy = v_raw / 65536.0
            # ResolutionInfo unit: 1 = pixels/inch, 2 = pixels/cm (convert to DPI)
            if h_unit == 2:
                hx *= 2.54
            if v_unit == 2:
                vy *= 2.54
            if math.isfinite(hx) and math.isfinite(vy) and hx > 0 and vy > 0:
                psd_res_x, psd_res_y = hx, vy
        elif res_id == 1032 and dlen >= 16:
            _gver, _gh, _gv, gcount = struct.unpack_from(">IIII", data, rpos)
            gpos = rpos + 16
            gend = rpos + dlen
            for _ in range(min(gcount, 1024)):
                if gpos + 5 > gend:
                    break
                gloc, gdir = struct.unpack_from(">iB", data, gpos)
                gpos += 5
                # PSD guide location is stored in 1/32 px units; direction 0=vertical, 1=horizontal
                psd_guides.append((round(gloc / 32.0), int(gdir)))
        elif res_id == 1039 and dlen > 0:
            psd_icc = data[rpos : rpos + dlen]
        rpos += dlen + (dlen % 2)
    pos = res_end

    len_fmt, len_sz = (">Q", 8) if version == 2 else (">I", 4)
    if pos + len_sz > len(data):
        raise ValueError("PSD truncated at layer/mask section length")
    lm_len = struct.unpack_from(len_fmt, data, pos)[0]
    pos += len_sz
    lm_end = pos + lm_len
    if lm_end > len(data):
        raise ValueError(
            f"PSD layer/mask section truncated (need {lm_end}, have {len(data)})"
        )

    layers: list[PsdLayerInfo] = []
    if lm_len > 0:
        if pos + len_sz > lm_end:
            raise ValueError("PSD truncated at layer info length")
        li_len = struct.unpack_from(len_fmt, data, pos)[0]
        pos += len_sz
        li_end = pos + li_len
        if li_end > lm_end:
            raise ValueError("PSD layer info section exceeds layer/mask bounds")
        if li_len > 0:
            if pos + 2 > li_end:
                raise ValueError("PSD truncated at layer count")
            lcount = abs(struct.unpack_from(">h", data, pos)[0])
            pos += 2
            if lcount > 512:
                raise ValueError(f"PSD layer count {lcount} exceeds sanity limit")

            raw_records: list[
                tuple[
                    str,
                    str,
                    int,
                    int,
                    int,
                    int,
                    str,
                    int,
                    bool,
                    str,
                    list[tuple[int, int]],
                    bool,
                    tuple[int, int, int, int] | None,
                ]
            ] = []
            for _ in range(lcount):
                if pos + 18 > li_end:
                    raise ValueError("PSD layer record truncated")
                top, left, bottom, right, num_ch = struct.unpack_from(
                    ">iiiiH", data, pos
                )
                pos += 18
                ch_specs: list[tuple[int, int]] = []
                ch_entry_sz = 10 if version == 2 else 6
                if pos + num_ch * ch_entry_sz > li_end:
                    raise ValueError("PSD channel info list truncated")
                for _ in range(num_ch):
                    if version == 2:
                        cid, clen = struct.unpack_from(">hQ", data, pos)
                    else:
                        cid, clen = struct.unpack_from(">hI", data, pos)
                    pos += ch_entry_sz
                    ch_specs.append((cid, clen))
                if pos + 16 > li_end:
                    raise ValueError("PSD blend/extra header truncated")
                if data[pos : pos + 4] != b"8BIM":
                    raise ValueError("PSD layer missing 8BIM blend signature")
                blend_key = data[pos + 4 : pos + 8].decode("ascii", errors="replace")
                opacity = data[pos + 8]
                flags = data[pos + 10]
                visible = (flags & 0x02) == 0
                extra_len = struct.unpack_from(">I", data, pos + 12)[0]
                pos += 16
                extra_end = pos + extra_len
                if extra_end > li_end:
                    raise ValueError("PSD layer extra data truncated")

                ep = pos
                if ep + 4 > extra_end:
                    raise ValueError("PSD layer mask data length truncated")
                mask_len = struct.unpack_from(">I", data, ep)[0]
                mask_rect: tuple[int, int, int, int] | None = None
                if mask_len >= 16 and ep + 20 <= extra_end:
                    mask_rect = struct.unpack_from(">iiii", data, ep + 4)
                ep += 4 + mask_len
                has_mask = mask_len > 0
                if ep + 4 > extra_end:
                    raise ValueError("PSD layer blending ranges truncated")
                br_len = struct.unpack_from(">I", data, ep)[0]
                ep += 4 + br_len
                if ep + 1 > extra_end:
                    raise ValueError("PSD layer name truncated")
                nlen = data[ep]
                if ep + 1 + nlen > extra_end:
                    raise ValueError("PSD layer Pascal name exceeds extra data")
                legacy_name = data[ep + 1 : ep + 1 + nlen].decode(
                    "latin-1", errors="replace"
                )
                ep += ((1 + nlen) + 3) & ~3
                luni_name, group_role = _parse_psd_additional_info(
                    data, ep, extra_end, version
                )
                effective_name = luni_name if luni_name is not None else legacy_name
                raw_records.append(
                    (
                        effective_name,
                        legacy_name,
                        top,
                        left,
                        bottom,
                        right,
                        blend_key,
                        opacity,
                        visible,
                        group_role,
                        ch_specs,
                        has_mask,
                        mask_rect,
                    )
                )
                pos = extra_end

            # Independently decode & retain every layer's channel planes against its bounds
            ch_dtype = ">u2" if depth == 16 else np.uint8
            psd_decoded_budget = 0
            for rec in raw_records:
                lw = max(0, rec[5] - rec[3])
                lh = max(0, rec[4] - rec[2])
                total_ch = sum(clen for _, clen in rec[10])
                if pos + total_ch > li_end:
                    raise ValueError("PSD channel pixel data truncated")
                ch_arrays: dict[int, np.ndarray] = {}
                for cid, clen in rec[10]:
                    if cid == -2 and rec[12] is not None:
                        mt, ml, mb, mr = rec[12]
                        cw, ch = max(0, mr - ml), max(0, mb - mt)
                    else:
                        cw, ch = lw, lh
                    if cw * ch > MAX_PROJECT_PIXELS:
                        raise ValueError(
                            f"PSD layer channel dimensions {cw}x{ch} exceed pixel limit"
                        )
                    bpc = 2 if depth == 16 else 1
                    psd_decoded_budget += cw * ch * bpc
                    if psd_decoded_budget > MAX_DECODED_BYTES:
                        raise ValueError(
                            f"PSD decoded channel memory exceeds {MAX_DECODED_BYTES} bytes"
                        )
                    decoded_plane = _decode_psd_plane(
                        data, pos, clen, cw, ch, depth, version
                    )
                    if cw > 0 and ch > 0 and depth in (8, 16):
                        ch_arrays[cid] = (
                            np.frombuffer(decoded_plane, dtype=ch_dtype)
                            .reshape((ch, cw))
                            .copy()
                        )
                    pos += clen
                layers.append(
                    PsdLayerInfo(
                        name=rec[0],
                        legacy_name=rec[1],
                        top=rec[2],
                        left=rec[3],
                        bottom=rec[4],
                        right=rec[5],
                        blend_key=rec[6],
                        opacity=rec[7],
                        visible=rec[8],
                        group_role=rec[9],
                        channel_data_bytes=total_ch,
                        has_mask=rec[11],
                        channels=ch_arrays,
                    )
                )

    # Independently decode the full trailing merged composite image section
    bpc_m = 2 if depth == 16 else 1
    if width * height * channels * bpc_m > MAX_DECODED_BYTES:
        raise ValueError(
            f"PSD merged image exceeds decoded memory budget ({MAX_DECODED_BYTES} bytes)"
        )
    merged_img = _decode_psd_merged(
        data, lm_end, width, height, channels, depth, version
    )

    return PsdInfo(
        version=version,
        channels=channels,
        height=height,
        width=width,
        depth=depth,
        color_mode=color_mode,
        layers=tuple(layers),
        has_merged_image=True,
        resolution_x=psd_res_x,
        resolution_y=psd_res_y,
        guides=tuple(sorted(psd_guides)),
        icc_profile=psd_icc,
        merged_image=merged_img,
    )


def parse_psd(path: Path) -> PsdInfo:
    """Read and parse a PSD file from disk with size preflight."""
    st = path.stat()
    if st.st_size > MAX_PROJECT_BYTES:
        raise ValueError(f"PSD exceeds {MAX_PROJECT_BYTES} bytes ({st.st_size})")
    return parse_psd_bytes(path.read_bytes())
