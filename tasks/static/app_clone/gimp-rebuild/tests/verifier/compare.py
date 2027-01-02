"""Image, XCF, PSD, PDF, and bounded JSON comparators for gimp-rebuild.

Enforces:
- Container/codec identity (PNG, JPEG, TIFF, WebP lossless/lossy, BMP, GIF, PPM, TGA).
- Native color model (Grayscale vs Indexed vs RGB), native alpha presence, and sample bit depth
  (including true 16-bit PNG comparison without downcasting to 8-bit).
- Size and dimension preflight before allocating pixel arrays.
- Windowed SSIM, PSNR, MAE, alpha MAE, and 1D Wasserstein (CDF L1 / Earth Mover's Distance)
  histogram similarity (immune to single-level palette bin-boundary cliffs).
- Bounded JSON decoding/conversion (never throws OverflowError/ValueError/RecursionError on
  malformed candidate output) with metric-appropriate tolerances.
- Full XCF/PSD structural verification (layer pixels, masks, guides, parasites, resolution,
  legacy & v018+ paths, PSD `luni` Unicode names and `lsct` group roles) and Poppler+Cairo PDF
  page/geometry/visual verification.
"""

from __future__ import annotations

import io
import json
import math
import struct
import subprocess
import tempfile
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageCms, ImageOps

from .xcf_inspect import (
    MAX_PROJECT_BYTES,
    _zlib_decompress_bounded,
    parse_psd,
    parse_xcf,
)

MAX_IMAGE_FILE_BYTES = 128 << 20  # 128 MiB file preflight cap
MAX_IMAGE_PIXELS = 4096 * 4096  # 16 MP sanity cap before allocating float64 arrays
MAX_JSON_BYTES = 1 << 20  # 1 MiB cap on candidate JSON stdout
MAX_JSON_DIGITS = 100
MAX_JSON_DEPTH = 32


@dataclass(frozen=True)
class ImageThresholds:
    """Acceptance thresholds for pixel comparison."""

    min_psnr: float = 36.0
    min_ssim: float = 0.985
    max_mae: float = 2.5
    max_alpha_mae: float = 2.5
    require_alpha_match: bool = True
    max_hist_emd: float = 0.035  # 1D Earth Mover's Distance normalized to [0, 1]


PRESETS: dict[str, ImageThresholds] = {
    "strict": ImageThresholds(
        min_psnr=40.0, min_ssim=0.992, max_mae=1.5, max_alpha_mae=1.5, max_hist_emd=0.02
    ),
    "filter": ImageThresholds(
        min_psnr=34.0, min_ssim=0.980, max_mae=3.5, max_alpha_mae=3.0, max_hist_emd=0.04
    ),
    "transform": ImageThresholds(
        min_psnr=30.0, min_ssim=0.965, max_mae=5.0, max_alpha_mae=4.0, max_hist_emd=0.06
    ),
    "lossy": ImageThresholds(
        min_psnr=29.0, min_ssim=0.955, max_mae=6.0, max_alpha_mae=5.0, max_hist_emd=0.07
    ),
    "text": ImageThresholds(
        min_psnr=24.0, min_ssim=0.930, max_mae=8.0, max_alpha_mae=8.0, max_hist_emd=0.08
    ),
    "vector": ImageThresholds(
        min_psnr=28.0, min_ssim=0.955, max_mae=6.0, max_alpha_mae=6.0, max_hist_emd=0.07
    ),
    "paint": ImageThresholds(
        min_psnr=18.5,
        min_ssim=0.880,
        max_mae=10.5,
        max_alpha_mae=10.5,
        max_hist_emd=0.04,
    ),
    "feather": ImageThresholds(
        min_psnr=34.0, min_ssim=0.980, max_mae=3.5, max_alpha_mae=3.0, max_hist_emd=0.04
    ),
    "blur_text": ImageThresholds(
        min_psnr=24.0, min_ssim=0.930, max_mae=8.0, max_alpha_mae=8.0, max_hist_emd=0.08
    ),
}


def _gaussian_kernel_1d(size: int = 11, sigma: float = 1.5) -> np.ndarray:
    coords = np.arange(size, dtype=np.float64) - (size - 1) / 2.0
    g = np.exp(-(coords**2) / (2.0 * sigma * sigma))
    return g / g.sum()


def _convolve2d_separable(img: np.ndarray, kernel: np.ndarray) -> np.ndarray:
    pad = len(kernel) // 2
    padded = np.pad(img, ((pad, pad), (pad, pad)), mode="reflect")
    tmp = np.zeros((padded.shape[0], img.shape[1]), dtype=np.float64)
    for k, w in enumerate(kernel):
        tmp += w * padded[:, k : k + img.shape[1]]
    out = np.zeros_like(img, dtype=np.float64)
    for k, w in enumerate(kernel):
        out += w * tmp[k : k + img.shape[0], :]
    return out


def compute_ssim_channel(a: np.ndarray, b: np.ndarray) -> float:
    """Compute windowed SSIM (Wang et al. 2004) on two 2D float64 arrays in [0, 255]."""
    c1 = (0.01 * 255.0) ** 2
    c2 = (0.03 * 255.0) ** 2
    h, w = a.shape
    if h < 11 or w < 11:
        mu_a, mu_b = float(a.mean()), float(b.mean())
        va, vb = float(a.var()), float(b.var())
        cov = float(((a - mu_a) * (b - mu_b)).mean())
        num = (2.0 * mu_a * mu_b + c1) * (2.0 * cov + c2)
        den = (mu_a * mu_a + mu_b * mu_b + c1) * (va + vb + c2)
        return float(num / den) if den > 0 else 1.0

    k = _gaussian_kernel_1d(11, 1.5)
    mu_a = _convolve2d_separable(a, k)
    mu_b = _convolve2d_separable(b, k)
    mu_a2 = mu_a * mu_a
    mu_b2 = mu_b * mu_b
    mu_ab = mu_a * mu_b
    sig_a2 = np.maximum(0.0, _convolve2d_separable(a * a, k) - mu_a2)
    sig_b2 = np.maximum(0.0, _convolve2d_separable(b * b, k) - mu_b2)
    sig_ab = _convolve2d_separable(a * b, k) - mu_ab
    num = (2.0 * mu_ab + c1) * (2.0 * sig_ab + c2)
    den = (mu_a2 + mu_b2 + c1) * (sig_a2 + sig_b2 + c2)
    ssim_map = num / np.maximum(den, 1e-12)
    return float(np.mean(ssim_map))


def _hist_emd(a: np.ndarray, b: np.ndarray) -> float:
    """Mean normalized 1D Earth Mover's Distance (CDF L1) across channels in [0, 1].

    Unlike hard-binned L1 histograms, EMD varies smoothly by at most 1/255 under 1-level palette
    rounding while strongly rejecting washed-out, inverted, or shifted color distributions.
    """
    dists: list[float] = []
    for c in range(a.shape[2]):
        ha, _ = np.histogram(a[:, :, c], bins=256, range=(0.0, 256.0))
        hb, _ = np.histogram(b[:, :, c], bins=256, range=(0.0, 256.0))
        sa = float(ha.sum()) or 1.0
        sb = float(hb.sum()) or 1.0
        cdf_a = np.cumsum(ha / sa)
        cdf_b = np.cumsum(hb / sb)
        dists.append(float(np.mean(np.abs(cdf_a - cdf_b))))
    return sum(dists) / len(dists)


def _validate_png_stream(raw: bytes) -> dict[str, Any]:
    """Strictly validate PNG signature, chunks/CRCs, PLTE bounds, finalized IDAT stream, and IEND."""
    if len(raw) < 33 or raw[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("invalid PNG signature")
    pos = 8
    ihdr_meta: dict[str, Any] | None = None
    idat_buf = bytearray()
    has_idat = False
    idat_closed = False
    has_iend = False
    has_trns = False
    plte_count = 0
    plte_len = 0
    actl_frames: int | None = None
    while pos < len(raw):
        if pos + 12 > len(raw):
            raise ValueError(f"truncated PNG chunk header at byte {pos}")
        clen = struct.unpack_from(">I", raw, pos)[0]
        ctype = raw[pos + 4 : pos + 8]
        data_start = pos + 8
        data_end = data_start + clen
        if data_end + 4 > len(raw):
            raise ValueError(f"truncated PNG chunk {ctype!r} at byte {pos}")
        cdata = raw[data_start:data_end]
        stored_crc = struct.unpack_from(">I", raw, data_end)[0]
        calc_crc = zlib.crc32(ctype + cdata) & 0xFFFFFFFF
        if stored_crc != calc_crc:
            raise ValueError(
                f"corrupt PNG chunk {ctype.decode('latin-1', errors='replace')} CRC "
                f"(0x{stored_crc:08x} != 0x{calc_crc:08x})"
            )
        # Critical PNG chunk check (ISO/IEC 15948 §5.6): bit 5 of byte 0 == 0 means critical.
        # Reject unknown critical chunks and out-of-place/duplicate critical chunks just like libpng.
        is_critical = (ctype[0] & 0x20) == 0
        if is_critical and ctype not in (b"IHDR", b"PLTE", b"IDAT", b"IEND"):
            raise ValueError(
                f"unknown critical PNG chunk {ctype.decode('latin-1', errors='replace')!r}"
            )
        if ihdr_meta is None:
            if ctype != b"IHDR" or clen != 13:
                raise ValueError("PNG missing valid leading IHDR chunk")
            w, h, bit_depth, color_type, comp_m, filt_m, interlace = struct.unpack(
                ">IIBBBBB", cdata
            )
            valid_depths = {
                0: (1, 2, 4, 8, 16),
                2: (8, 16),
                3: (1, 2, 4, 8),
                4: (8, 16),
                6: (8, 16),
            }
            if (
                w == 0
                or h == 0
                or w * h > MAX_IMAGE_PIXELS
                or color_type not in valid_depths
                or bit_depth not in valid_depths[color_type]
                or comp_m != 0
                or filt_m != 0
                or interlace not in (0, 1)
            ):
                raise ValueError(
                    f"invalid PNG IHDR parameters ({w}x{h}, depth={bit_depth}, type={color_type}, interlace={interlace})"
                )
            model_map = {0: "gray", 2: "rgb", 3: "indexed", 4: "gray", 6: "rgb"}
            ihdr_meta = {
                "width": w,
                "height": h,
                "bit_depth": bit_depth,
                "color_type": color_type,
                "interlace": interlace,
                "color_model": model_map[color_type],
                "has_alpha": color_type in (4, 6),
            }
        elif ctype == b"IHDR":
            raise ValueError("duplicate PNG IHDR chunk")
        elif ctype == b"PLTE":
            if has_idat:
                raise ValueError("PNG PLTE chunk appears after IDAT")
            if ihdr_meta["color_type"] in (0, 4):
                raise ValueError(
                    f"PNG PLTE chunk forbidden for grayscale color type {ihdr_meta['color_type']}"
                )
            plte_count += 1
            if plte_count > 1:
                raise ValueError("duplicate PNG PLTE chunk")
            plte_len = clen
        elif ctype == b"tRNS":
            if has_idat:
                idat_closed = True
            has_trns = True
        elif ctype == b"acTL" and clen >= 4:
            if has_idat:
                idat_closed = True
            actl_frames = struct.unpack_from(">I", cdata, 0)[0]
        elif ctype == b"IDAT":
            if idat_closed:
                raise ValueError("non-consecutive PNG IDAT chunks")
            has_idat = True
            idat_buf.extend(cdata)
        elif ctype == b"IEND":
            if clen != 0:
                raise ValueError("PNG IEND chunk has non-zero length")
            has_iend = True
            pos = data_end + 4
            break
        else:
            if has_idat:
                idat_closed = True
        pos = data_end + 4
    if ihdr_meta is None or not has_idat or not has_iend:
        raise ValueError("incomplete PNG stream (missing IHDR, IDAT, or IEND)")

    plte_entries: int | None = None
    if ihdr_meta["color_type"] == 3:
        if plte_count != 1:
            raise ValueError("indexed PNG missing required PLTE chunk before IDAT")
        if plte_len == 0 or plte_len % 3 != 0:
            raise ValueError(f"invalid indexed PNG PLTE length ({plte_len} bytes)")
        plte_entries = plte_len // 3
        max_entries = 1 << ihdr_meta["bit_depth"]
        if plte_entries > max_entries:
            raise ValueError(
                f"indexed PNG PLTE has {plte_entries} entries, exceeding max {max_entries} "
                f"for {ihdr_meta['bit_depth']}-bit index width"
            )

    # Independently verify complete, checksum-valid zlib stream & exact scanline byte length
    w = ihdr_meta["width"]
    h = ihdr_meta["height"]
    ch_map = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
    bits_pp = ch_map[ihdr_meta["color_type"]] * ihdr_meta["bit_depth"]
    if ihdr_meta["interlace"] == 0:
        expected_len = h * (1 + (w * bits_pp + 7) // 8)
    else:
        expected_len = 0
        for x0, y0, dx, dy in _ADAM7_PASSES:
            pw = (w - x0 + dx - 1) // dx
            ph = (h - y0 + dy - 1) // dy
            if pw > 0 and ph > 0:
                expected_len += ph * (1 + (pw * bits_pp + 7) // 8)
    decomp = zlib.decompressobj()
    try:
        chunk_out = decomp.decompress(bytes(idat_buf), expected_len + 1)
        if len(chunk_out) > expected_len:
            raise ValueError("PNG IDAT inflated beyond expected scanline byte length")
        tail_out = decomp.flush()
    except zlib.error as exc:
        raise ValueError(f"corrupt PNG IDAT zlib stream: {exc}") from exc
    inflated = chunk_out + tail_out
    if len(inflated) != expected_len:
        raise ValueError(
            f"PNG IDAT decoded length {len(inflated)} != expected {expected_len}"
        )
    if not decomp.eof:
        raise ValueError(
            "incomplete or unfinalized PNG IDAT zlib stream (missing EOF/checksum)"
        )

    # For indexed PNGs, validate every decoded palette index is within [0, plte_entries - 1]
    if plte_entries is not None:
        bd = ihdr_meta["bit_depth"]
        mv = memoryview(inflated)
        pass_dims = (
            [(w, h)]
            if ihdr_meta["interlace"] == 0
            else [
                ((w - x0 + dx - 1) // dx, (h - y0 + dy - 1) // dy)
                for x0, y0, dx, dy in _ADAM7_PASSES
                if (w - x0 + dx - 1) // dx > 0 and (h - y0 + dy - 1) // dy > 0
            ]
        )
        off = 0
        for pw, ph in pass_dims:
            row_bytes = (pw * bd + 7) // 8
            rows_arr, off = _unfilter_png_rows(mv, off, row_bytes, ph, 1)
            if rows_arr is None:
                raise ValueError("invalid PNG scanline filter type in indexed IDAT")
            if bd == 8:
                max_idx = int(np.max(rows_arr)) if rows_arr.size else -1
            else:
                # Unpack 1/2/4-bit MSB-first pixel indices and ignore trailing row padding bits
                per_byte = 8 // bd
                mask = (1 << bd) - 1
                shifts = [8 - bd * (k + 1) for k in range(per_byte)]
                unpacked = np.stack(
                    [(rows_arr >> sh) & mask for sh in shifts], axis=-1
                ).reshape(ph, -1)[:, :pw]
                max_idx = int(np.max(unpacked)) if unpacked.size else -1
            if max_idx >= plte_entries:
                raise ValueError(
                    f"indexed PNG pixel index {max_idx} out of range for PLTE ({plte_entries} entries)"
                )

    if has_trns:
        ihdr_meta["has_alpha"] = True
    if actl_frames is not None and actl_frames > 1:
        ihdr_meta["actl_frames"] = actl_frames
    return ihdr_meta


def _inspect_png_header(path: Path) -> dict[str, Any]:
    """Read, validate (chunk CRCs + IEND), and parse PNG IHDR + tRNS metadata."""
    return _validate_png_stream(path.read_bytes())


def _unfilter_png_rows(
    mv: memoryview, offset: int, w: int, h: int, bpp: int
) -> tuple[np.ndarray | None, int]:
    """Unfilter `h` PNG scanlines of width `w` pixels (`bpp` bytes/pixel) starting at `offset`."""
    stride = w * bpp
    needed = h * (1 + stride)
    if offset + needed > len(mv):
        return None, offset
    out = np.zeros((h, stride), dtype=np.uint8)
    for y in range(h):
        row_off = offset + y * (1 + stride)
        ftype = mv[row_off]
        row = np.frombuffer(
            mv[row_off + 1 : row_off + 1 + stride], dtype=np.uint8
        ).astype(np.int32)
        prev = (
            out[y - 1].astype(np.int32) if y > 0 else np.zeros(stride, dtype=np.int32)
        )
        if ftype == 0:
            recon = row
        elif ftype == 1:
            recon = row.copy()
            for x in range(bpp, stride):
                recon[x] = (recon[x] + recon[x - bpp]) & 0xFF
        elif ftype == 2:
            recon = (row + prev) & 0xFF
        elif ftype == 3:
            recon = row.copy()
            for x in range(stride):
                left = recon[x - bpp] if x >= bpp else 0
                recon[x] = (recon[x] + ((left + prev[x]) >> 1)) & 0xFF
        elif ftype == 4:
            recon = row.copy()
            for x in range(stride):
                a = recon[x - bpp] if x >= bpp else 0
                b = prev[x]
                c = prev[x - bpp] if x >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                recon[x] = (recon[x] + pr) & 0xFF
        else:
            return None, offset
        out[y] = recon.astype(np.uint8)
    return out, offset + needed


_ADAM7_PASSES = (
    (0, 0, 8, 8),
    (4, 0, 8, 8),
    (0, 4, 4, 8),
    (2, 0, 4, 4),
    (0, 2, 2, 4),
    (1, 0, 2, 2),
    (0, 1, 1, 2),
)


def _decode_png_u16(path: Path) -> np.ndarray | None:
    """Decode a 16-bit PNG (non-interlaced or Adam7-interlaced) directly into uint16 (H, W, C)."""
    raw = path.read_bytes()
    if len(raw) < 33 or raw[:8] != b"\x89PNG\r\n\x1a\n" or raw[12:16] != b"IHDR":
        return None
    w, h, bit_depth, color_type, _comp, _filt, interlace = struct.unpack(
        ">IIBBBBB", raw[16:29]
    )
    if bit_depth != 16 or interlace not in (0, 1) or w * h > MAX_IMAGE_PIXELS:
        return None
    ch_map = {0: 1, 2: 3, 4: 2, 6: 4}
    channels = ch_map.get(color_type)
    if channels is None:
        return None
    idat = bytearray()
    pos = 8
    while pos + 12 <= len(raw):
        clen = struct.unpack_from(">I", raw, pos)[0]
        ctype = raw[pos + 4 : pos + 8]
        if pos + 12 + clen > len(raw):
            return None
        if ctype == b"IDAT":
            idat.extend(raw[pos + 8 : pos + 8 + clen])
        elif ctype == b"IEND":
            break
        pos += 12 + clen
    bpp = channels * 2
    if interlace == 0:
        expected_inflated = h * (1 + w * bpp)
    else:
        expected_inflated = 0
        for x0, y0, dx, dy in _ADAM7_PASSES:
            pw = (w - x0 + dx - 1) // dx
            ph = (h - y0 + dy - 1) // dy
            if pw > 0 and ph > 0:
                expected_inflated += ph * (1 + pw * bpp)
    try:
        inflated = _zlib_decompress_bounded(bytes(idat), expected_inflated)
    except (zlib.error, ValueError):
        return None
    mv = memoryview(inflated)
    if interlace == 0:
        out, end_off = _unfilter_png_rows(mv, 0, w, h, bpp)
        if out is None or end_off != len(mv):
            return None
        return np.frombuffer(out.tobytes(), dtype=">u2").reshape((h, w, channels))

    # Adam7 7-pass reconstruction
    full = np.zeros((h, w, channels), dtype=np.uint16)
    off = 0
    for x0, y0, dx, dy in _ADAM7_PASSES:
        pw = (w - x0 + dx - 1) // dx
        ph = (h - y0 + dy - 1) // dy
        if pw <= 0 or ph <= 0:
            continue
        sub, off = _unfilter_png_rows(mv, off, pw, ph, bpp)
        if sub is None:
            return None
        pass_arr = np.frombuffer(sub.tobytes(), dtype=">u2").reshape((ph, pw, channels))
        full[y0::dy, x0::dx, :] = pass_arr
    if off != len(mv):
        return None
    return full


def _validate_gif_stream(raw: bytes) -> None:
    """Strictly validate GIF87a/GIF89a structure, sub-block termination, image blocks, and 0x3B trailer."""
    if len(raw) < 14 or raw[:6] not in (b"GIF87a", b"GIF89a"):
        raise ValueError("invalid GIF signature")
    pos = 6
    _w, _h, packed, _bg, _aspect = struct.unpack_from("<HHBBB", raw, pos)
    pos += 7
    if packed & 0x80:
        gct_sz = 3 * (1 << ((packed & 0x07) + 1))
        pos += gct_sz
        if pos > len(raw):
            raise ValueError("truncated GIF Global Color Table")

    def _skip_subblocks(p: int) -> int:
        while True:
            if p >= len(raw):
                raise ValueError(
                    "truncated GIF data sub-block (missing 0x00 terminator)"
                )
            sz = raw[p]
            p += 1
            if sz == 0:
                return p
            if p + sz > len(raw):
                raise ValueError("truncated GIF data sub-block payload")
            p += sz

    n_images = 0
    saw_trailer = False
    while pos < len(raw):
        intro = raw[pos]
        pos += 1
        if intro == 0x3B:  # Trailer
            saw_trailer = True
            break
        if intro == 0x21:  # Extension
            if pos >= len(raw):
                raise ValueError("truncated GIF extension label")
            pos += 1  # label
            pos = _skip_subblocks(pos)
        elif intro == 0x2C:  # Image Descriptor
            if pos + 9 > len(raw):
                raise ValueError("truncated GIF Image Descriptor")
            _l, _t, _iw, _ih, ipacked = struct.unpack_from("<HHHHB", raw, pos)
            pos += 9
            if ipacked & 0x80:
                lct_sz = 3 * (1 << ((ipacked & 0x07) + 1))
                pos += lct_sz
                if pos > len(raw):
                    raise ValueError("truncated GIF Local Color Table")
            if pos >= len(raw):
                raise ValueError("truncated GIF LZW minimum code size")
            lzw_min = raw[pos]
            pos += 1
            if lzw_min < 2 or lzw_min > 8:
                raise ValueError(f"invalid GIF LZW minimum code size: {lzw_min}")
            pos = _skip_subblocks(pos)
            n_images += 1
        else:
            raise ValueError(
                f"unexpected GIF block introducer 0x{intro:02x} at byte {pos - 1}"
            )
    if not saw_trailer or n_images == 0:
        raise ValueError(
            "incomplete GIF stream (missing image descriptor or 0x3B trailer)"
        )


def _validate_bmp_stream(raw: bytes) -> dict[str, Any]:
    """Validate BMP header/offset/payload and return native color model and per-channel bit depth."""
    if len(raw) < 26 or raw[:2] != b"BM":
        raise ValueError("invalid BMP signature")
    _file_size, _res, pixel_offset, dib_size = struct.unpack_from("<IIII", raw, 2)
    if dib_size < 12 or 14 + dib_size > len(raw):
        raise ValueError(f"invalid BMP DIB header size ({dib_size})")
    if pixel_offset < 14 + dib_size or pixel_offset >= len(raw):
        raise ValueError(
            f"invalid BMP pixel data offset ({pixel_offset} for DIB size {dib_size}, file len {len(raw)})"
        )
    out: dict[str, Any] = {}
    if dib_size >= 40:
        bw, bh, _planes, bpp, comp, _img_sz, _xppm, _yppm, clr_used = (
            struct.unpack_from("<iiHHIIiiI", raw, 18)
        )
        if bw <= 0 or bh == 0 or bpp not in (1, 2, 4, 8, 16, 24, 32):
            raise ValueError(f"invalid BMP DIB dimensions/bpp ({bw}x{bh}, bpp={bpp})")
        if bpp <= 8:
            n_pal = clr_used if clr_used > 0 else (1 << bpp)
            if pixel_offset < 14 + dib_size + 4 * n_pal:
                raise ValueError(
                    f"BMP pixel offset {pixel_offset} overlaps color table ({n_pal} entries)"
                )
            out["color_model"] = "indexed"
            out["bit_depth"] = bpp
        elif bpp == 16:
            # 16-bit BMP uses RGB555/RGB565 (5-bit channel precision, not 8-bit)
            out["color_model"] = "rgb"
            out["bit_depth"] = 5
        else:
            out["color_model"] = "rgb"
            out["bit_depth"] = 8
        if comp == 0:
            row_stride = ((bw * bpp + 31) // 32) * 4
            if pixel_offset + row_stride * abs(bh) > len(raw):
                raise ValueError(
                    "BMP pixel array truncated relative to pixel_offset and dimensions"
                )
    return out


def _inspect_pnm_header(path: Path) -> dict[str, Any]:
    """Parse PNM (PBM/PGM/PPM) ASCII/binary header to extract exact native MAXVAL and sample depth."""
    with path.open("rb") as f:
        head = f.read(4096)
    tokens: list[bytes] = []
    i = 0
    n = len(head)
    need = 4  # magic, width, height, [maxval]
    while i < n and len(tokens) < need:
        ch = head[i : i + 1]
        if ch in b" \t\r\n":
            i += 1
            continue
        if ch == b"#":
            nl = head.find(b"\n", i)
            if nl == -1:
                break
            i = nl + 1
            continue
        j = i
        while j < n and head[j : j + 1] not in b" \t\r\n#":
            j += 1
        tokens.append(head[i:j])
        if len(tokens) == 1 and tokens[0] in (b"P1", b"P4"):
            need = 3
        i = j
    if len(tokens) < 3:
        return {}
    magic = tokens[0]
    out: dict[str, Any] = {}
    if magic in (b"P1", b"P4"):
        out["color_model"] = "gray"
        out["bit_depth"] = 1
        out["pnm_maxval"] = 1
    elif magic in (b"P2", b"P3", b"P5", b"P6") and len(tokens) >= 4:
        maxval = int(tokens[3])
        if maxval <= 0 or maxval > 65535:
            raise ValueError(f"invalid PNM MAXVAL: {maxval}")
        out["color_model"] = "gray" if magic in (b"P2", b"P5") else "rgb"
        out["pnm_maxval"] = maxval
        out["bit_depth"] = max(1, math.ceil(math.log2(maxval + 1)))
    return out


def _inspect_webp_encoding(path: Path) -> str | None:
    """Return 'lossless' or 'lossy' for a RIFF WEBP container by walking chunks to EOF."""
    file_size = path.stat().st_size
    if file_size < 16 or file_size > MAX_IMAGE_FILE_BYTES:
        return None
    with path.open("rb") as f:
        hdr = f.read(12)
        if len(hdr) < 12 or hdr[:4] != b"RIFF" or hdr[8:12] != b"WEBP":
            return None
        riff_sz = struct.unpack_from("<I", hdr, 4)[0]
        riff_end = min(file_size, 8 + riff_sz)
        pos = 12
        for _ in range(512):
            if pos + 8 > riff_end:
                break
            f.seek(pos)
            ch_hdr = f.read(8)
            if len(ch_hdr) < 8:
                break
            tag = ch_hdr[:4]
            sz = struct.unpack_from("<I", ch_hdr, 4)[0]
            if tag == b"VP8L":
                return "lossless"
            if tag == b"VP8 ":
                return "lossy"
            nxt = pos + 8 + sz + (sz & 1)
            if nxt <= pos or nxt > riff_end + 1:
                break
            pos = nxt
    return None


def _native_color_model(mode: str) -> str:
    if mode in ("1", "L", "LA", "La", "I", "I;16", "I;16B", "I;16L", "F"):
        return "gray"
    if mode in ("P", "PA"):
        return "indexed"
    if mode in ("RGB", "RGBA", "RGBa", "RGBX"):
        return "rgb"
    if mode == "CMYK":
        return "cmyk"
    if mode == "YCbCr":
        return "ycbcr"
    if mode == "LAB":
        return "lab"
    if mode == "HSV":
        return "hsv"
    return mode.lower()


def _extract_dpi(im: Image.Image, fmt: str) -> tuple[float, float] | None:
    """Extract normalized (xdpi, ydpi) in dots-per-inch when stored in raster metadata."""
    if fmt == "TIFF" and hasattr(im, "tag_v2"):
        xr = im.tag_v2.get(282)
        yr = im.tag_v2.get(283)
        unit = im.tag_v2.get(296, 2)  # 2=inch, 3=cm
        if xr is not None and yr is not None:
            try:
                fx, fy = float(xr), float(yr)
                if unit == 3:
                    fx *= 2.54
                    fy *= 2.54
                if math.isfinite(fx) and math.isfinite(fy) and fx > 0 and fy > 0:
                    return (fx, fy)
            except (TypeError, ValueError):
                pass
    dpi = im.info.get("dpi")
    if isinstance(dpi, (tuple, list)) and len(dpi) == 2:
        try:
            fx, fy = float(dpi[0]), float(dpi[1])
            if math.isfinite(fx) and math.isfinite(fy) and fx > 0 and fy > 0:
                return (fx, fy)
        except (TypeError, ValueError):
            pass
    return None


def _compare_icc_profiles(sub_icc: bytes, ref_icc: bytes) -> tuple[bool, str]:
    """Compare two ICC profiles by their effective color->sRGB transform (RGB or GRAY, not raw bytes)."""
    if sub_icc == ref_icc:
        return True, "identical"
    try:
        p_ref = ImageCms.ImageCmsProfile(io.BytesIO(ref_icc))
        p_sub = ImageCms.ImageCmsProfile(io.BytesIO(sub_icc))
        ref_cs = (
            str(getattr(p_ref.profile, "xcolor_space", "RGB") or "RGB").strip().upper()
        )
        sub_cs = (
            str(getattr(p_sub.profile, "xcolor_space", "RGB") or "RGB").strip().upper()
        )
        if ref_cs != sub_cs:
            return (
                False,
                f"ICC color space mismatch: candidate {sub_cs} != reference {ref_cs}",
            )
        p_srgb = ImageCms.createProfile("sRGB")
        if ref_cs == "GRAY":
            ramp = np.arange(256, dtype=np.uint8).reshape((16, 16))
            probe = Image.fromarray(ramp, mode="L")
            t_ref = ImageCms.buildTransformFromOpenProfiles(p_ref, p_srgb, "L", "RGB")
            t_sub = ImageCms.buildTransformFromOpenProfiles(p_sub, p_srgb, "L", "RGB")
        else:
            # Build a deterministic 6x6x6 RGB probe grid (216 colors) and compare sRGB mappings
            grid = np.linspace(0, 255, 6, dtype=np.uint8)
            rr, gg, bb = np.meshgrid(grid, grid, grid, indexing="ij")
            cube = np.stack([rr, gg, bb], axis=-1).reshape((18, 12, 3))
            probe = Image.fromarray(cube, mode="RGB")
            t_ref = ImageCms.buildTransformFromOpenProfiles(p_ref, p_srgb, "RGB", "RGB")
            t_sub = ImageCms.buildTransformFromOpenProfiles(p_sub, p_srgb, "RGB", "RGB")
        out_ref = np.asarray(ImageCms.applyTransform(probe, t_ref), dtype=np.float64)
        out_sub = np.asarray(ImageCms.applyTransform(probe, t_sub), dtype=np.float64)
        mae = float(np.mean(np.abs(out_sub - out_ref)))
        max_d = float(np.max(np.abs(out_sub - out_ref)))
        if mae > 4.0 or max_d > 14.0:
            return (
                False,
                f"ICC color transform mismatch (MAE={mae:.2f}, max={max_d:.1f})",
            )
        return True, f"equivalent (MAE={mae:.2f})"
    except Exception as exc:  # noqa: BLE001
        return False, f"invalid ICC profile: {type(exc).__name__}: {exc}"


def _inspect_image_meta(path: Path) -> dict[str, Any]:
    """Preflight file size, container integrity, dimensions, color model, depth, frames, and metadata."""
    st = path.stat()
    if st.st_size == 0:
        raise ValueError(f"empty image file: {path.name}")
    if st.st_size > MAX_IMAGE_FILE_BYTES:
        raise ValueError(f"image exceeds {MAX_IMAGE_FILE_BYTES} bytes: {path.name}")
    with Image.open(path) as im:
        fmt = (im.format or "").upper()
        w, h = im.size
        mode = im.mode
        has_alpha = ("A" in mode) or ("transparency" in im.info)
        bit_depth = 16 if ("16" in mode) else 8
        color_model = _native_color_model(mode)
        n_frames = int(getattr(im, "n_frames", 1) or 1)
        dpi = _extract_dpi(im, fmt)
        icc_raw = im.info.get("icc_profile")
        icc_profile = (
            bytes(icc_raw)
            if isinstance(icc_raw, (bytes, bytearray)) and len(icc_raw) > 0
            else None
        )
        orientation = 1
        try:
            exif = im.getexif()
            if exif and 274 in exif:
                o_val = int(exif[274])
                if 1 <= o_val <= 8:
                    orientation = o_val
        except Exception:  # noqa: BLE001
            orientation = 1
        tiff_compression: int | None = None
        tiff_already_transposed = False
        if fmt == "TIFF" and hasattr(im, "tag_v2"):
            bps = im.tag_v2.get(258)  # BitsPerSample
            if isinstance(bps, (tuple, list)) and bps:
                bit_depth = int(max(bps))
            elif isinstance(bps, int):
                bit_depth = bps
            photo = im.tag_v2.get(
                262
            )  # PhotometricInterpretation (0/1=gray, 2=rgb, 3=palette, 5=cmyk, 6=ycbcr, 8-10=lab)
            if photo in (0, 1):
                color_model = "gray"
            elif photo == 3:
                color_model = "indexed"
            elif photo == 2:
                color_model = "rgb"
            elif photo == 5:
                color_model = "cmyk"
            elif photo == 6:
                color_model = "ycbcr"
            elif photo in (8, 9, 10):
                color_model = "lab"
            extra = im.tag_v2.get(338)  # ExtraSamples (alpha)
            if isinstance(extra, (tuple, list)) and extra:
                has_alpha = True
            comp_tag = im.tag_v2.get(259)
            if isinstance(comp_tag, int):
                tiff_compression = comp_tag
            orient_tag = im.tag_v2.get(274)
            if isinstance(orient_tag, int) and 1 <= orient_tag <= 8:
                orientation = orient_tag
            # Pillow's libtiff decoder can already normalize rotated TIFF dimensions when opened;
            # derive display size via exif_transpose once to avoid double-swapping width and height.
            if orientation != 1:
                im.load()
                t_im = ImageOps.exif_transpose(im)
                disp_w, disp_h = t_im.size
                tiff_already_transposed = True
    if not tiff_already_transposed:
        disp_w, disp_h = (h, w) if orientation in (5, 6, 7, 8) else (w, h)
    meta: dict[str, Any] = {
        "format": fmt,
        "width": w,
        "height": h,
        "display_width": disp_w,
        "display_height": disp_h,
        "orientation": orientation,
        "mode": mode,
        "color_model": color_model,
        "has_alpha": has_alpha,
        "bit_depth": bit_depth,
        "n_frames": n_frames,
        "dpi": dpi,
        "icc_profile": icc_profile,
        "tiff_compression": tiff_compression,
        "webp_encoding": None,
        "pnm_maxval": None,
    }
    if fmt == "PNG":
        png_h = _inspect_png_header(path)
        meta["bit_depth"] = png_h["bit_depth"]
        meta["color_model"] = png_h["color_model"]
        meta["has_alpha"] = png_h["has_alpha"]
        if png_h.get("actl_frames", 1) > meta["n_frames"]:
            meta["n_frames"] = int(png_h["actl_frames"])
    elif fmt == "WEBP":
        meta["webp_encoding"] = _inspect_webp_encoding(path)
    elif fmt == "GIF":
        _validate_gif_stream(path.read_bytes())
    elif fmt == "BMP":
        bmp_info = _validate_bmp_stream(path.read_bytes())
        if "bit_depth" in bmp_info:
            meta["bit_depth"] = bmp_info["bit_depth"]
        if "color_model" in bmp_info:
            meta["color_model"] = bmp_info["color_model"]
    elif fmt == "PPM":
        pnm_info = _inspect_pnm_header(path)
        if "bit_depth" in pnm_info:
            meta["bit_depth"] = pnm_info["bit_depth"]
        if "color_model" in pnm_info:
            meta["color_model"] = pnm_info["color_model"]
        if "pnm_maxval" in pnm_info:
            meta["pnm_maxval"] = pnm_info["pnm_maxval"]
    return meta


def image_metrics(
    sub_path: Path,
    ref_path: Path,
    *,
    strict_format: bool = True,
    expected_tiff_compression: int | None = None,
) -> dict[str, Any]:
    """Validate format/mode/depth/dimensions/orientation before loading pixels, then compute metrics."""
    if not sub_path.is_file():
        return {"ok": False, "error": f"candidate image missing: {sub_path.name}"}
    if not ref_path.is_file():
        return {"ok": False, "error": f"reference image missing: {ref_path.name}"}

    try:
        ref_meta = _inspect_image_meta(ref_path)
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "error": f"reference image unreadable: {type(exc).__name__}: {exc}",
        }
    try:
        sub_meta = _inspect_image_meta(sub_path)
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "error": f"candidate image unreadable: {type(exc).__name__}: {exc}",
        }

    if strict_format and sub_meta["format"] != ref_meta["format"]:
        return {
            "ok": False,
            "error": f"format mismatch: candidate {sub_meta['format']} != reference {ref_meta['format']}",
            "sub_format": sub_meta["format"],
            "ref_format": ref_meta["format"],
        }
    if (sub_meta["width"], sub_meta["height"]) != (
        ref_meta["width"],
        ref_meta["height"],
    ):
        return {
            "ok": False,
            "error": (
                f"dimension mismatch: candidate {sub_meta['width']}x{sub_meta['height']} "
                f"!= reference {ref_meta['width']}x{ref_meta['height']}"
            ),
            "sub_size": [sub_meta["width"], sub_meta["height"]],
            "ref_size": [ref_meta["width"], ref_meta["height"]],
        }
    if (sub_meta["display_width"], sub_meta["display_height"]) != (
        ref_meta["display_width"],
        ref_meta["display_height"],
    ):
        return {
            "ok": False,
            "error": (
                f"display orientation dimension mismatch: candidate "
                f"{sub_meta['display_width']}x{sub_meta['display_height']} (orientation={sub_meta['orientation']}) "
                f"!= reference {ref_meta['display_width']}x{ref_meta['display_height']} "
                f"(orientation={ref_meta['orientation']})"
            ),
        }
    if sub_meta["width"] * sub_meta["height"] > MAX_IMAGE_PIXELS:
        return {
            "ok": False,
            "error": f"image dimensions exceed {MAX_IMAGE_PIXELS} pixels",
        }

    if strict_format:
        if sub_meta["color_model"] != ref_meta["color_model"]:
            return {
                "ok": False,
                "error": (
                    f"color model mismatch: candidate {sub_meta['color_model']} ({sub_meta['mode']}) "
                    f"!= reference {ref_meta['color_model']} ({ref_meta['mode']})"
                ),
            }
        # Allow any legal PNG palette index packing width (1/2/4/8-bit) for indexed PNGs;
        # enforce exact sample bit depth for direct-color/grayscale outputs.
        indexed_png = (
            ref_meta["format"] == "PNG"
            and ref_meta["color_model"] == "indexed"
            and sub_meta["color_model"] == "indexed"
        )
        if indexed_png:
            if sub_meta["bit_depth"] not in (1, 2, 4, 8):
                return {
                    "ok": False,
                    "error": f"invalid indexed PNG bit depth: {sub_meta['bit_depth']}",
                }
            # Enforce palette color-count budget on quantized indexed PNGs (e.g. 16-color conversion)
            with Image.open(ref_path) as im_ri, Image.open(sub_path) as im_si:
                im_ri.load()
                im_si.load()
                ref_used = len(
                    np.unique(np.asarray(im_ri.convert("RGB")).reshape(-1, 3), axis=0)
                )
                sub_used = len(
                    np.unique(np.asarray(im_si.convert("RGB")).reshape(-1, 3), axis=0)
                )
                if ref_used <= 32 and sub_used > max(
                    ref_used + 2, int(ref_used * 1.25)
                ):
                    return {
                        "ok": False,
                        "error": (
                            f"indexed PNG exceeds quantized color count "
                            f"({sub_used} distinct colors vs reference {ref_used})"
                        ),
                    }
        elif sub_meta["bit_depth"] != ref_meta["bit_depth"]:
            return {
                "ok": False,
                "error": (
                    f"sample bit depth mismatch: candidate {sub_meta['bit_depth']}-bit "
                    f"!= reference {ref_meta['bit_depth']}-bit"
                ),
            }
        if (
            ref_meta["pnm_maxval"] is not None
            and sub_meta["pnm_maxval"] != ref_meta["pnm_maxval"]
        ):
            return {
                "ok": False,
                "error": (
                    f"PPM MAXVAL mismatch: candidate {sub_meta['pnm_maxval']} "
                    f"!= reference {ref_meta['pnm_maxval']}"
                ),
            }
        if sub_meta["has_alpha"] != ref_meta["has_alpha"]:
            return {
                "ok": False,
                "error": (
                    f"alpha channel presence mismatch: candidate has_alpha={sub_meta['has_alpha']} "
                    f"!= reference has_alpha={ref_meta['has_alpha']}"
                ),
            }
        if sub_meta["n_frames"] != ref_meta["n_frames"]:
            return {
                "ok": False,
                "error": (
                    f"frame/page count mismatch: candidate {sub_meta['n_frames']} "
                    f"!= reference {ref_meta['n_frames']}"
                ),
            }
        if (
            ref_meta["format"] == "WEBP"
            and ref_meta["webp_encoding"] is not None
            and sub_meta["webp_encoding"] != ref_meta["webp_encoding"]
        ):
            return {
                "ok": False,
                "error": (
                    f"WebP encoding mismatch: candidate {sub_meta['webp_encoding']} "
                    f"!= reference {ref_meta['webp_encoding']}"
                ),
            }
        if ref_meta["format"] == "TIFF":
            if (
                expected_tiff_compression is not None
                and ref_meta["tiff_compression"] == expected_tiff_compression
                and sub_meta["tiff_compression"] != expected_tiff_compression
            ):
                return {
                    "ok": False,
                    "error": (
                        f"TIFF compression mismatch: candidate tag {sub_meta['tiff_compression']} "
                        f"!= expected tag {expected_tiff_compression}"
                    ),
                }
            if ref_meta["tiff_compression"] not in (None, 1) and sub_meta[
                "tiff_compression"
            ] in (None, 1):
                return {
                    "ok": False,
                    "error": (
                        f"TIFF compression ignored: candidate uncompressed ({sub_meta['tiff_compression']}) "
                        f"!= reference compressed ({ref_meta['tiff_compression']})"
                    ),
                }
        if ref_meta["icc_profile"] is not None:
            if sub_meta["icc_profile"] is None:
                return {"ok": False, "error": "candidate dropped ICC color profile"}
            ok_icc, msg_icc = _compare_icc_profiles(
                sub_meta["icc_profile"], ref_meta["icc_profile"]
            )
            if not ok_icc:
                return {"ok": False, "error": msg_icc}
        if sub_meta["icc_profile"] is not None:
            try:
                p_sub_chk = ImageCms.ImageCmsProfile(
                    io.BytesIO(sub_meta["icc_profile"])
                )
                sub_icc_cs = (
                    str(getattr(p_sub_chk.profile, "xcolor_space", "") or "")
                    .strip()
                    .upper()
                )
                expected_cs_map = {
                    "rgb": "RGB",
                    "indexed": "RGB",
                    "gray": "GRAY",
                    "cmyk": "CMYK",
                    "lab": "LAB",
                }
                exp_cs = expected_cs_map.get(sub_meta["color_model"])
                if (
                    exp_cs
                    and sub_icc_cs
                    and sub_icc_cs != exp_cs
                    and not (
                        sub_meta["color_model"] == "indexed" and sub_icc_cs == "GRAY"
                    )
                ):
                    return {
                        "ok": False,
                        "error": f"ICC profile color space {sub_icc_cs} incompatible with image color model {sub_meta['color_model']}",
                    }
            except Exception as exc:  # noqa: BLE001
                return {
                    "ok": False,
                    "error": f"invalid candidate ICC profile: {type(exc).__name__}: {exc}",
                }
        if ref_meta["dpi"] is not None:
            rx, ry = ref_meta["dpi"]
            non_default = abs(rx - 72.0) > 1.5 or abs(ry - 72.0) > 1.5
            if sub_meta["dpi"] is None:
                if non_default:
                    return {
                        "ok": False,
                        "error": f"candidate dropped non-default resolution ({rx:.1f}x{ry:.1f} DPI)",
                    }
            else:
                sx, sy = sub_meta["dpi"]
                tol_x = max(2.5, 0.015 * rx)
                tol_y = max(2.5, 0.015 * ry)
                if abs(sx - rx) > tol_x or abs(sy - ry) > tol_y:
                    return {
                        "ok": False,
                        "error": (
                            f"resolution mismatch: candidate {sx:.1f}x{sy:.1f} DPI "
                            f"!= reference {rx:.1f}x{ry:.1f} DPI"
                        ),
                    }

    # True 16-bit PNG comparison in native 16-bit sample units (supports both non-interlaced and Adam7)
    u16_mae_native: float | None = None
    if (
        ref_meta["format"] == "PNG"
        and ref_meta["bit_depth"] == 16
        and sub_meta["bit_depth"] == 16
    ):
        ref_u16 = _decode_png_u16(ref_path)
        sub_u16 = _decode_png_u16(sub_path)
        if ref_u16 is not None:
            if sub_u16 is None or sub_u16.shape != ref_u16.shape:
                return {
                    "ok": False,
                    "error": "candidate 16-bit PNG payload could not be decoded",
                }
            u16_mae_native = float(
                np.mean(np.abs(sub_u16.astype(np.float64) - ref_u16.astype(np.float64)))
            )
            # Reject systematic low-byte truncation (e.g. byte-shift v << 8 leaving all low bytes 0)
            ref_low_nz = float(np.mean((ref_u16 & 0xFF) != 0))
            sub_low_zero = float(np.mean((sub_u16 & 0xFF) == 0))
            if ref_low_nz > 0.5 and sub_low_zero > 0.98:
                return {
                    "ok": False,
                    "error": (
                        f"16-bit PNG lost low-byte precision (98%+ zero low bytes; "
                        f"native u16 MAE={u16_mae_native:.1f})"
                    ),
                }
            if u16_mae_native > 32.0:
                return {
                    "ok": False,
                    "error": f"16-bit PNG native sample MAE {u16_mae_native:.1f} > 32.0 (out of 65535)",
                }

    # Safe decode to RGBA for unified visual similarity metrics (supports multi-frame images)
    n_frames = min(int(ref_meta["n_frames"]), 64)
    try:
        im_s = Image.open(sub_path)
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "error": f"candidate decode failed: {type(exc).__name__}: {exc}",
        }
    im_r = Image.open(ref_path)
    try:
        worst_psnr = 99.9
        worst_ssim = 1.0
        worst_mae = 0.0
        worst_rmse = 0.0
        worst_p99 = 0.0
        worst_max = 0.0
        worst_alpha_mae = 0.0
        worst_hist_emd = 0.0
        ref_has_transp = False
        sub_has_transp = False
        for fidx in range(n_frames):
            try:
                if fidx > 0:
                    im_s.seek(fidx)
                    im_r.seek(fidx)
                im_s.load()
                frame_s = (
                    ImageOps.exif_transpose(im_s)
                    if sub_meta["orientation"] != 1
                    else im_s
                )
                sub_rgba = np.asarray(frame_s.convert("RGBA"), dtype=np.float64)
            except Exception as exc:  # noqa: BLE001
                return {
                    "ok": False,
                    "error": f"candidate frame {fidx} decode failed: {type(exc).__name__}: {exc}",
                }
            im_r.load()
            frame_r = (
                ImageOps.exif_transpose(im_r) if ref_meta["orientation"] != 1 else im_r
            )
            ref_rgba = np.asarray(frame_r.convert("RGBA"), dtype=np.float64)
            if sub_rgba.shape != ref_rgba.shape:
                return {
                    "ok": False,
                    "error": f"frame {fidx} shape mismatch: {sub_rgba.shape} != {ref_rgba.shape}",
                }

            sub_a = sub_rgba[:, :, 3]
            ref_a = ref_rgba[:, :, 3]
            alpha_diff = np.abs(sub_a - ref_a)
            f_alpha_mae = float(np.mean(alpha_diff))

            sub_pre = sub_rgba[:, :, :3] * (sub_a[:, :, None] / 255.0)
            ref_pre = ref_rgba[:, :, :3] * (ref_a[:, :, None] / 255.0)
            rgb_diff = np.abs(sub_pre - ref_pre)
            all_diff = np.concatenate([rgb_diff, alpha_diff[:, :, None]], axis=2)

            f_mae = float(np.mean(all_diff))
            f_mse = float(np.mean(all_diff * all_diff))
            f_rmse = math.sqrt(f_mse)
            f_psnr = (
                99.9 if f_mse <= 1e-12 else 10.0 * math.log10((255.0 * 255.0) / f_mse)
            )
            f_p99 = float(np.percentile(all_diff, 99.0))
            f_max = float(np.max(all_diff))

            ssim_vals = [
                compute_ssim_channel(sub_pre[:, :, c], ref_pre[:, :, c])
                for c in range(3)
            ]
            if ref_meta["has_alpha"] or sub_meta["has_alpha"]:
                ssim_vals.append(compute_ssim_channel(sub_a, ref_a))
            f_ssim = float(sum(ssim_vals) / len(ssim_vals))
            f_emd = _hist_emd(
                np.concatenate([sub_pre, sub_a[:, :, None]], axis=2),
                np.concatenate([ref_pre, ref_a[:, :, None]], axis=2),
            )

            worst_psnr = min(worst_psnr, f_psnr)
            worst_ssim = min(worst_ssim, f_ssim)
            worst_mae = max(worst_mae, f_mae)
            worst_rmse = max(worst_rmse, f_rmse)
            worst_p99 = max(worst_p99, f_p99)
            worst_max = max(worst_max, f_max)
            worst_alpha_mae = max(worst_alpha_mae, f_alpha_mae)
            worst_hist_emd = max(worst_hist_emd, f_emd)
            ref_has_transp = ref_has_transp or bool(np.min(ref_a) < 250.0)
            sub_has_transp = sub_has_transp or bool(np.min(sub_a) < 250.0)
    finally:
        im_s.close()
        im_r.close()

    psnr, ssim, mae, rmse, p99, max_err, alpha_mae, hist_emd = (
        worst_psnr,
        worst_ssim,
        worst_mae,
        worst_rmse,
        worst_p99,
        worst_max,
        worst_alpha_mae,
        worst_hist_emd,
    )

    return {
        "ok": True,
        "format": ref_meta["format"],
        "width": ref_meta["width"],
        "height": ref_meta["height"],
        "bit_depth": ref_meta["bit_depth"],
        "color_model": ref_meta["color_model"],
        "sub_mode": sub_meta["mode"],
        "ref_mode": ref_meta["mode"],
        "sub_has_alpha": sub_meta["has_alpha"],
        "ref_has_alpha": ref_meta["has_alpha"],
        "ref_has_transparency": ref_has_transp,
        "sub_has_transparency": sub_has_transp,
        "psnr": round(psnr, 3),
        "ssim": round(ssim, 5),
        "mae": round(mae, 4),
        "rmse": round(rmse, 4),
        "p99": round(p99, 3),
        "max_err": round(max_err, 3),
        "alpha_mae": round(alpha_mae, 4),
        "hist_emd": round(hist_emd, 5),
    }


def compare_images(
    sub_path: Path,
    ref_path: Path,
    preset: str = "strict",
    thresholds: ImageThresholds | None = None,
    *,
    strict_format: bool = True,
    expected_tiff_compression: int | None = None,
) -> tuple[bool, str, dict[str, Any]]:
    """Compare two image files against format, channel/depth, and visual thresholds."""
    th = thresholds or PRESETS.get(preset, PRESETS["strict"])
    m = image_metrics(
        sub_path,
        ref_path,
        strict_format=strict_format,
        expected_tiff_compression=expected_tiff_compression,
    )
    if not m.get("ok"):
        return False, str(m.get("error", "image comparison failed")), m

    reasons: list[str] = []
    if (
        th.require_alpha_match
        and m["ref_has_transparency"]
        and not m["sub_has_transparency"]
    ):
        reasons.append("candidate lost transparency/alpha channel")
    if m["psnr"] < th.min_psnr:
        reasons.append(f"PSNR {m['psnr']:.2f} dB < {th.min_psnr:.2f} dB")
    if m["ssim"] < th.min_ssim:
        reasons.append(f"SSIM {m['ssim']:.4f} < {th.min_ssim:.4f}")
    if m["mae"] > th.max_mae:
        reasons.append(f"MAE {m['mae']:.2f} > {th.max_mae:.2f}")
    if m["alpha_mae"] > th.max_alpha_mae:
        reasons.append(f"alpha MAE {m['alpha_mae']:.2f} > {th.max_alpha_mae:.2f}")
    if m["hist_emd"] > th.max_hist_emd:
        reasons.append(f"hist EMD {m['hist_emd']:.4f} > {th.max_hist_emd:.4f}")

    if preset in ("feather", "blur_text", "paint"):
        with Image.open(sub_path) as im_s, Image.open(ref_path) as im_r:
            sub_rgb = np.asarray(im_s.convert("RGB"), dtype=np.float64)
            ref_rgb = np.asarray(im_r.convert("RGB"), dtype=np.float64)
        if preset == "feather":
            ref_l = (
                0.299 * ref_rgb[:, :, 0]
                + 0.587 * ref_rgb[:, :, 1]
                + 0.114 * ref_rgb[:, :, 2]
            )
            sub_l = (
                0.299 * sub_rgb[:, :, 0]
                + 0.587 * sub_rgb[:, :, 1]
                + 0.114 * sub_rgb[:, :, 2]
            )
            ys, xs = np.where(ref_l < 10.0)
            if ys.size >= 100:
                y0, y1, x0, x1 = (
                    int(ys.min()),
                    int(ys.max()),
                    int(xs.min()),
                    int(xs.max()),
                )
                xm0, xm1 = x0 + (x1 - x0) // 4, x1 - (x1 - x0) // 4
                ym0, ym1 = y0 + (y1 - y0) // 4, y1 - (y1 - y0) // 4
                h_im, w_im = ref_l.shape
                bands = [
                    (
                        sub_l[max(0, y0 - 24) : min(h_im, y0 + 24), xm0:xm1],
                        ref_l[max(0, y0 - 24) : min(h_im, y0 + 24), xm0:xm1],
                        1,
                    ),
                    (
                        sub_l[max(0, y1 - 24) : min(h_im, y1 + 24), xm0:xm1],
                        ref_l[max(0, y1 - 24) : min(h_im, y1 + 24), xm0:xm1],
                        1,
                    ),
                    (
                        sub_l[ym0:ym1, max(0, x0 - 24) : min(w_im, x0 + 24)],
                        ref_l[ym0:ym1, max(0, x0 - 24) : min(w_im, x0 + 24)],
                        0,
                    ),
                    (
                        sub_l[ym0:ym1, max(0, x1 - 24) : min(w_im, x1 + 24)],
                        ref_l[ym0:ym1, max(0, x1 - 24) : min(w_im, x1 + 24)],
                        0,
                    ),
                ]
                maes: list[float] = []
                w_diffs: list[float] = []
                for sb, rb, ax in bands:
                    if sb.size == 0 or rb.size == 0:
                        continue
                    maes.append(float(np.mean(np.abs(sb - rb))))
                    sp = np.mean(sb, axis=ax)
                    rp = np.mean(rb, axis=ax)
                    hi = max(float(np.max(rp)), 1.0)
                    sw = float(np.sum((sp > 0.1 * hi) & (sp < 0.9 * hi)))
                    rw = float(np.sum((rp > 0.1 * hi) & (rp < 0.9 * hi)))
                    w_diffs.append(abs(sw - rw))
                if maes and w_diffs:
                    band_mae = float(np.mean(maes))
                    mean_w_diff = float(np.mean(w_diffs))
                    m["feather_band_mae"] = round(band_mae, 3)
                    m["feather_width_diff_px"] = round(mean_w_diff, 2)
                    if mean_w_diff > 1.75:
                        reasons.append(
                            f"feather transition width diff {mean_w_diff:.2f} px > 1.75 px"
                        )
                    if band_mae > 3.5:
                        reasons.append(f"feather edge-band MAE {band_mae:.2f} > 3.50")
        elif preset == "blur_text":
            h_im = ref_rgb.shape[0]
            bg_diff = np.abs(sub_rgb[h_im // 2 :] - ref_rgb[h_im // 2 :])
            bg_mae = float(np.mean(bg_diff))
            bg_mse = float(np.mean(bg_diff * bg_diff))
            bg_psnr = (
                99.9 if bg_mse <= 1e-12 else 10.0 * math.log10((255.0 * 255.0) / bg_mse)
            )
            m["bg_lower_psnr"] = round(bg_psnr, 3)
            m["bg_lower_mae"] = round(bg_mae, 4)
            if bg_psnr < 39.0:
                reasons.append(f"background blur PSNR {bg_psnr:.2f} dB < 39.00 dB")
            if bg_mae > 1.75:
                reasons.append(f"background blur MAE {bg_mae:.2f} > 1.75")
        elif preset == "paint":
            h_im, w_im = ref_rgb.shape[:2]
            if h_im >= 11 and w_im >= 11:
                border = np.concatenate(
                    [
                        ref_rgb[:4, :, :].reshape(-1, 3),
                        ref_rgb[-4:, :, :].reshape(-1, 3),
                        ref_rgb[:, :4, :].reshape(-1, 3),
                        ref_rgb[:, -4:, :].reshape(-1, 3),
                    ],
                    axis=0,
                )
                bg_rgb = np.median(border, axis=0)
                ref_stroke = np.max(np.abs(ref_rgb - bg_rgb), axis=2) > 40.0
                sub_stroke = np.max(np.abs(sub_rgb - bg_rgb), axis=2) > 40.0
                ref_int = np.all(
                    np.lib.stride_tricks.sliding_window_view(ref_stroke, (9, 9)),
                    axis=(2, 3),
                )
                sub_int = np.all(
                    np.lib.stride_tricks.sliding_window_view(sub_stroke, (9, 9)),
                    axis=(2, 3),
                )
                ref_crop = ref_rgb[4 : h_im - 4, 4 : w_im - 4]
                sub_crop = sub_rgb[4 : h_im - 4, 4 : w_im - 4]
                mid_x = ref_int.shape[1] // 2
                max_arm_diff = 0.0
                for arm_name, x_sl in (
                    ("left_arm", slice(None, mid_x)),
                    ("right_arm", slice(mid_x, None)),
                ):
                    r_mask = ref_int[:, x_sl]
                    s_mask = sub_int[:, x_sl]
                    r_cnt = int(np.sum(r_mask))
                    s_cnt = int(np.sum(s_mask))
                    if r_cnt < 80:
                        continue
                    min_s = max(20, int(0.25 * r_cnt))
                    if s_cnt < min_s:
                        reasons.append(
                            f"paint {arm_name} missing solid interior ({s_cnt} < {min_s} px)"
                        )
                        continue
                    r_med = np.median(ref_crop[:, x_sl][r_mask], axis=0)
                    s_med = np.median(sub_crop[:, x_sl][s_mask], axis=0)
                    ch_diff = float(np.max(np.abs(s_med - r_med)))
                    max_arm_diff = max(max_arm_diff, ch_diff)
                    if ch_diff > 12.0:
                        reasons.append(
                            f"paint {arm_name} interior RGB {tuple(round(float(v)) for v in s_med)} != "
                            f"ref {tuple(round(float(v)) for v in r_med)} (max channel diff {ch_diff:.1f} > 12.0)"
                        )
                m["paint_interior_rgb_diff"] = round(max_arm_diff, 2)

    if reasons:
        return False, "; ".join(reasons), m
    return (
        True,
        f"match (PSNR={m['psnr']:.2f}dB, SSIM={m['ssim']:.4f}, MAE={m['mae']:.2f})",
        m,
    )


_BLEND_MODE_EQUIV: dict[int, int] = {
    0: 28,
    3: 30,
    4: 31,
    5: 23,
    6: 32,
    7: 33,
    8: 34,
    9: 35,
    10: 36,
    11: 37,
    12: 38,
    13: 39,
    14: 40,
    15: 41,
    16: 42,
    17: 43,
    18: 44,
    19: 45,
    20: 46,
    21: 47,
}


def _modes_compatible(a: int, b: int) -> bool:
    return a == b or _BLEND_MODE_EQUIV.get(a) == b or _BLEND_MODE_EQUIV.get(b) == a


def _effective_composite_space(raw_space: int) -> int:
    """Resolve XCF PROP_COMPOSITE_SPACE (signed int32: <0 is AUTO(abs), 0 is AUTO/omitted -> 1)."""
    if raw_space < 0:
        return -raw_space
    if raw_space > 0:
        return raw_space
    return 1


_FONT_FAMILY_ALIASES: dict[str, str] = {
    "dejavu sans": "dejavu sans",
    "dejavusans": "dejavu sans",
    "sans": "dejavu sans",
    "sans-serif": "dejavu sans",
    "dejavu serif": "dejavu serif",
    "dejavuserif": "dejavu serif",
    "serif": "dejavu serif",
    "dejavu sans mono": "dejavu sans mono",
    "dejavusansmono": "dejavu sans mono",
    "monospace": "dejavu sans mono",
    "mono": "dejavu sans mono",
    "liberation sans": "liberation sans",
    "liberationsans": "liberation sans",
}


def _normalize_font_spec(raw_font: str) -> tuple[str, str]:
    """Normalize a font string into canonical `(family, style)` using explicit aliases."""
    s = " ".join(raw_font.replace("_", " ").replace("-", " ").lower().split())
    style = "regular"
    for suffix, canon in (
        (" bold italic", "bold italic"),
        (" bold oblique", "bold italic"),
        (" italic bold", "bold italic"),
        (" oblique bold", "bold italic"),
        (" bold", "bold"),
        (" italic", "italic"),
        (" oblique", "italic"),
        (" book", "regular"),
        (" regular", "regular"),
        (" normal", "regular"),
        (" roman", "regular"),
    ):
        if s.endswith(suffix):
            style = canon
            s = s[: -len(suffix)].strip()
            break
    fam = _FONT_FAMILY_ALIASES.get(s, s)
    return fam, style


def _srgb_to_linear(arr: np.ndarray) -> np.ndarray:
    x = np.clip(arr / 255.0, 0.0, 1.0)
    return np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4)


def _linear_to_srgb(arr: np.ndarray) -> np.ndarray:
    x = np.clip(arr, 0.0, 1.0)
    return (
        np.where(x <= 0.0031308, x * 12.92, 1.055 * (x ** (1.0 / 2.4)) - 0.055) * 255.0
    )


def _blur_layer_gaussian(
    arr: np.ndarray, sigma_x: float, sigma_y: float, *, linear_rgb: bool = True
) -> np.ndarray:
    """Apply separable Gaussian blur (in linear RGB or sRGB) to an (H, W, C) uint8 array."""
    out = arr.astype(np.float64)
    if linear_rgb and out.shape[2] >= 3:
        out = out.copy()
        out[:, :, :3] = _srgb_to_linear(out[:, :, :3])
    if sigma_x > 0.05:
        rad_x = max(1, min(64, math.ceil(3.0 * sigma_x)))
        kx = _gaussian_kernel_1d(2 * rad_x + 1, sigma_x)
        pad_x = len(kx) // 2
        for c in range(out.shape[2]):
            padded = np.pad(out[:, :, c], ((0, 0), (pad_x, pad_x)), mode="edge")
            acc = np.zeros_like(out[:, :, c])
            for idx_k, w_k in enumerate(kx):
                acc += w_k * padded[:, idx_k : idx_k + out.shape[1]]
            out[:, :, c] = acc
    if sigma_y > 0.05:
        rad_y = max(1, min(64, math.ceil(3.0 * sigma_y)))
        ky = _gaussian_kernel_1d(2 * rad_y + 1, sigma_y)
        pad_y = len(ky) // 2
        for c in range(out.shape[2]):
            padded = np.pad(out[:, :, c], ((pad_y, pad_y), (0, 0)), mode="edge")
            acc = np.zeros_like(out[:, :, c])
            for idx_k, w_k in enumerate(ky):
                acc += w_k * padded[idx_k : idx_k + out.shape[0], :]
            out[:, :, c] = acc
    if linear_rgb and out.shape[2] >= 3:
        out[:, :, :3] = _linear_to_srgb(out[:, :, :3])
    return out


def compare_xcf_structure(
    sub_path: Path, ref_path: Path
) -> tuple[bool, str, dict[str, Any]]:
    """Compare XCF structure, pixel hierarchies, masks, guides, paths, resolution, and parasites."""
    if not sub_path.is_file():
        return False, f"candidate XCF missing: {sub_path.name}", {}
    try:
        sub = parse_xcf(sub_path)
    except Exception as exc:  # noqa: BLE001
        return False, f"invalid candidate XCF: {exc}", {}
    ref = parse_xcf(ref_path)

    issues: list[str] = []
    if (sub.width, sub.height) != (ref.width, ref.height):
        issues.append(f"canvas {sub.width}x{sub.height} != {ref.width}x{ref.height}")
    if sub.base_type != ref.base_type:
        issues.append(f"base_type {sub.base_type} != {ref.base_type}")
    if sub.precision != ref.precision:
        issues.append(f"precision {sub.precision} != {ref.precision}")
    if ref.base_type == 2 and sub.colormap_colors != ref.colormap_colors:
        issues.append(
            f"indexed colormap {sub.colormap_colors} != {ref.colormap_colors}"
        )
    if len(sub.layers) != len(ref.layers):
        issues.append(f"layer count {len(sub.layers)} != {len(ref.layers)}")
    else:
        for i, (sl, rl) in enumerate(zip(sub.layers, ref.layers, strict=True)):
            if sl.name != rl.name:
                issues.append(f"layer[{i}] name {sl.name!r} != {rl.name!r}")
            if not rl.is_group and sl.layer_type != rl.layer_type:
                issues.append(
                    f"layer[{i}] ({rl.name}) layer_type {sl.layer_type} != {rl.layer_type} "
                    f"(alpha/channel structure mismatch)"
                )
            if not sl.has_valid_pixels:
                issues.append(
                    f"layer[{i}] ({rl.name}) missing or corrupt pixel tile hierarchy"
                )
            elif not rl.is_group and not rl.is_text and rl.pixels is not None:
                if sl.pixels is None:
                    issues.append(
                        f"layer[{i}] ({rl.name}) could not decode pixel tiles"
                    )
                elif sl.pixels.shape != rl.pixels.shape:
                    issues.append(
                        f"layer[{i}] ({rl.name}) pixel shape {sl.pixels.shape} != {rl.pixels.shape}"
                    )
                else:
                    # Independently verify decoded layer pixels (catches hidden layer blanking/discard!)
                    if ref.base_type == 2 and rl.layer_type in (4, 5):
                        if not sub.colormap or not ref.colormap:
                            issues.append(
                                f"layer[{i}] ({rl.name}) indexed XCF missing colormap"
                            )
                        else:
                            sub_idx = sl.pixels[:, :, 0]
                            ref_idx = rl.pixels[:, :, 0]
                            if sub_idx.size > 0 and int(np.max(sub_idx)) >= len(
                                sub.colormap
                            ):
                                issues.append(
                                    f"layer[{i}] ({rl.name}) indexed pixel {int(np.max(sub_idx))} "
                                    f"out of range for colormap of {len(sub.colormap)} colors"
                                )
                            elif ref_idx.size > 0 and int(np.max(ref_idx)) < len(
                                ref.colormap
                            ):
                                sub_pal = np.asarray(sub.colormap, dtype=np.float64)
                                ref_pal = np.asarray(ref.colormap, dtype=np.float64)
                                sub_rgb = sub_pal[sub_idx]
                                ref_rgb = ref_pal[ref_idx]
                                if (
                                    rl.layer_type == 5
                                    and sl.pixels.shape[2] >= 2
                                    and rl.pixels.shape[2] >= 2
                                ):
                                    sub_a = sl.pixels[:, :, 1:2].astype(np.float64)
                                    ref_a = rl.pixels[:, :, 1:2].astype(np.float64)
                                    sub_comp = np.concatenate(
                                        [sub_rgb * (sub_a / 255.0), sub_a], axis=2
                                    )
                                    ref_comp = np.concatenate(
                                        [ref_rgb * (ref_a / 255.0), ref_a], axis=2
                                    )
                                    l_mae = float(np.mean(np.abs(sub_comp - ref_comp)))
                                else:
                                    l_mae = float(np.mean(np.abs(sub_rgb - ref_rgb)))
                                if l_mae > 8.0:
                                    issues.append(
                                        f"layer[{i}] ({rl.name}) indexed pixel color mismatch (MAE={l_mae:.2f})"
                                    )
                    elif ref.precision in (100, 150, 175):
                        ref_active_fx = [e for e in rl.effects if e.visible]
                        sub_active_fx = [e for e in sl.effects if e.visible]
                        ref_blur_only = (
                            len(ref_active_fx) == 1
                            and ref_active_fx[0].operation == "gegl:gaussian-blur"
                        )
                        if ref_blur_only and not sub_active_fx:
                            # Allow semantically equivalent destructive baking of Gaussian Blur into layer pixels,
                            # while rejecting an unblurred layer or a blur baked at the wrong trial sigma.
                            sx = float(ref_active_fx[0].args.get("std-dev-x", 0.0))
                            sy = float(ref_active_fx[0].args.get("std-dev-y", 0.0))
                            sub_f = sl.pixels.astype(np.float64)
                            expected_lin = _blur_layer_gaussian(
                                rl.pixels, sx, sy, linear_rgb=True
                            )
                            expected_srgb = _blur_layer_gaussian(
                                rl.pixels, sx, sy, linear_rgb=False
                            )
                            mae_lin = float(np.mean(np.abs(sub_f - expected_lin)))
                            mae_srgb = float(np.mean(np.abs(sub_f - expected_srgb)))
                            use_lin = mae_lin <= mae_srgb
                            b_mae = mae_lin if use_lin else mae_srgb
                            raw_mae = float(
                                np.mean(np.abs(sub_f - rl.pixels.astype(np.float64)))
                            )
                            if b_mae > 8.0 or (max(sx, sy) >= 1.0 and raw_mae < b_mae):
                                issues.append(
                                    f"layer[{i}] ({rl.name}) missing Gaussian Blur effect "
                                    f"(no gegl:gaussian-blur filter and pixel MAE vs blurred={b_mae:.2f})"
                                )
                            elif max(sx, sy) >= 1.5:
                                # Check neighboring trial sigmas (+/- 1.0) in the same color space so
                                # baking a wrong sigma (e.g. 3.5 or 5.5 instead of 4.5) is rejected.
                                for delta in (-1.0, 1.0):
                                    nx = max(0.5, sx + delta)
                                    ny = max(0.5, sy + delta)
                                    neigh = _blur_layer_gaussian(
                                        rl.pixels, nx, ny, linear_rgb=use_lin
                                    )
                                    n_mae = float(np.mean(np.abs(sub_f - neigh)))
                                    if n_mae < b_mae * 0.85 and (b_mae - n_mae) > 0.35:
                                        issues.append(
                                            f"layer[{i}] ({rl.name}) baked Gaussian Blur matches wrong sigma "
                                            f"({nx:.1f}/{ny:.1f}, MAE={n_mae:.2f}) better than requested "
                                            f"({sx:.1f}/{sy:.1f}, MAE={b_mae:.2f})"
                                        )
                                        break
                        else:
                            l_mae = float(
                                np.mean(
                                    np.abs(
                                        sl.pixels.astype(np.float64)
                                        - rl.pixels.astype(np.float64)
                                    )
                                )
                            )
                            if l_mae > 8.0:
                                issues.append(
                                    f"layer[{i}] ({rl.name}) pixel payload mismatch (MAE={l_mae:.2f})"
                                )
                    elif ref.precision in (600, 650) and sl.pixels.shape[2] % 4 == 0:
                        sf = np.frombuffer(sl.pixels.tobytes(), dtype=">f4")
                        rf = np.frombuffer(rl.pixels.tobytes(), dtype=">f4")
                        if not np.all(np.isfinite(sf)):
                            issues.append(
                                f"layer[{i}] ({rl.name}) non-finite float pixel samples"
                            )
                        else:
                            f_mae = float(
                                np.mean(
                                    np.abs(
                                        sf.astype(np.float64) - rf.astype(np.float64)
                                    )
                                )
                            )
                            if f_mae > 0.04:
                                issues.append(
                                    f"layer[{i}] ({rl.name}) float pixel payload mismatch (MAE={f_mae:.4f})"
                                )
            if (sl.width, sl.height) != (rl.width, rl.height) and not rl.is_text:
                issues.append(
                    f"layer[{i}] ({rl.name}) size {sl.width}x{sl.height} != {rl.width}x{rl.height}"
                )
            if abs(sl.opacity - rl.opacity) > 0.015:
                issues.append(
                    f"layer[{i}] ({rl.name}) opacity {sl.opacity:.3f} != {rl.opacity:.3f}"
                )
            if not _modes_compatible(sl.mode, rl.mode):
                issues.append(f"layer[{i}] ({rl.name}) mode {sl.mode} != {rl.mode}")
            if not rl.is_group:
                s_cs = _effective_composite_space(sl.composite_space)
                r_cs = _effective_composite_space(rl.composite_space)
                if s_cs != r_cs:
                    issues.append(
                        f"layer[{i}] ({rl.name}) composite_space {s_cs} != {r_cs}"
                    )
                if sl.blend_space > 0 or rl.blend_space > 0:
                    s_bs = (
                        _effective_composite_space(sl.blend_space)
                        if sl.blend_space != 0
                        else abs(rl.blend_space)
                    )
                    r_bs = _effective_composite_space(rl.blend_space)
                    if s_bs != r_bs:
                        issues.append(
                            f"layer[{i}] ({rl.name}) blend_space {s_bs} != {r_bs}"
                        )
            if sl.visible != rl.visible:
                issues.append(
                    f"layer[{i}] ({rl.name}) visible {sl.visible} != {rl.visible}"
                )
            if (sl.offset_x, sl.offset_y) != (
                rl.offset_x,
                rl.offset_y,
            ) and not rl.is_text:
                issues.append(
                    f"layer[{i}] ({rl.name}) offset ({sl.offset_x},{sl.offset_y}) != ({rl.offset_x},{rl.offset_y})"
                )
            if sl.has_mask != rl.has_mask:
                issues.append(
                    f"layer[{i}] ({rl.name}) has_mask {sl.has_mask} != {rl.has_mask}"
                )
            elif sl.has_mask:
                if sl.apply_mask != rl.apply_mask:
                    issues.append(
                        f"layer[{i}] ({rl.name}) apply_mask {sl.apply_mask} != {rl.apply_mask}"
                    )
                if not sl.mask_has_valid_pixels:
                    issues.append(
                        f"layer[{i}] ({rl.name}) mask has missing/corrupt pixel hierarchy"
                    )
                elif rl.mask_pixels is not None:
                    if (
                        sl.mask_pixels is None
                        or sl.mask_pixels.shape != rl.mask_pixels.shape
                    ):
                        issues.append(
                            f"layer[{i}] ({rl.name}) mask pixel shape mismatch "
                            f"{None if sl.mask_pixels is None else sl.mask_pixels.shape} != {rl.mask_pixels.shape}"
                        )
                    else:
                        m_mae = float(
                            np.mean(
                                np.abs(
                                    sl.mask_pixels.astype(np.float64)
                                    - rl.mask_pixels.astype(np.float64)
                                )
                            )
                        )
                        if m_mae > 8.0:
                            issues.append(
                                f"layer[{i}] ({rl.name}) mask pixel payload mismatch (MAE={m_mae:.2f})"
                            )
            if sl.is_group != rl.is_group:
                issues.append(
                    f"layer[{i}] ({rl.name}) is_group {sl.is_group} != {rl.is_group}"
                )
            if sl.parent_chain != rl.parent_chain:
                issues.append(
                    f"layer[{i}] ({rl.name}) group parent {sl.parent_chain!r} != {rl.parent_chain!r}"
                )
            if rl.is_text:
                if not sl.is_text:
                    issues.append(
                        f"layer[{i}] ({rl.name}) missing editable text layer parasite"
                    )
                else:
                    if (
                        rl.text_content is not None
                        and sl.text_content != rl.text_content
                    ):
                        issues.append(
                            f"layer[{i}] ({rl.name}) text content {sl.text_content!r} != {rl.text_content!r}"
                        )
                    if rl.text_font is not None and (
                        not sl.text_font
                        or _normalize_font_spec(sl.text_font)
                        != _normalize_font_spec(rl.text_font)
                    ):
                        issues.append(
                            f"layer[{i}] ({rl.name}) text font {sl.text_font!r} != {rl.text_font!r}"
                        )
                    if rl.text_size_px is not None and (
                        sl.text_size_px is None
                        or abs(sl.text_size_px - rl.text_size_px) > 1.0
                    ):
                        issues.append(
                            f"layer[{i}] ({rl.name}) text font size {sl.text_size_px} != {rl.text_size_px}"
                        )
            # Non-destructive layer effects check (when reference has active effects and candidate
            # also uses non-destructive effects, or for any non-blur effect not handled by pixel baking).
            ref_fx = [e for e in rl.effects if e.visible]
            sub_fx = [e for e in sl.effects if e.visible]
            if ref_fx:
                ref_blur_baked_ok = (
                    len(ref_fx) == 1
                    and ref_fx[0].operation == "gegl:gaussian-blur"
                    and not sub_fx
                    and not rl.is_group
                    and not rl.is_text
                    and rl.pixels is not None
                    and ref.precision in (100, 150, 175)
                )
                if not ref_blur_baked_ok:
                    if [e.operation for e in sub_fx] != [e.operation for e in ref_fx]:
                        issues.append(
                            f"layer[{i}] ({rl.name}) active effects {[e.operation for e in sub_fx]} "
                            f"!= {[e.operation for e in ref_fx]}"
                        )
                    else:
                        for se, re_fx in zip(sub_fx, ref_fx, strict=True):
                            if abs(se.opacity - re_fx.opacity) > 0.02:
                                issues.append(
                                    f"layer[{i}] ({rl.name}) effect {re_fx.operation} opacity {se.opacity} != {re_fx.opacity}"
                                )
                            for k in ("std-dev-x", "std-dev-y"):
                                if k in re_fx.args:
                                    rv = float(re_fx.args[k])
                                    sv = se.args.get(k)
                                    if sv is None or abs(float(sv) - rv) > 0.15:
                                        issues.append(
                                            f"layer[{i}] ({rl.name}) effect {re_fx.operation} {k}={sv} != {rv}"
                                        )

    # Custom standalone channels: compare count, names, visibility, and decoded mask pixels
    sub_custom_ch = [c for c in sub.channels if not c.is_selection]
    ref_custom_ch = [c for c in ref.channels if not c.is_selection]
    if len(sub_custom_ch) != len(ref_custom_ch):
        issues.append(
            f"custom channel count {len(sub_custom_ch)} != {len(ref_custom_ch)}"
        )
    else:
        for ci, (sc, rc) in enumerate(zip(sub_custom_ch, ref_custom_ch, strict=True)):
            if sc.name != rc.name:
                issues.append(f"channel[{ci}] name {sc.name!r} != {rc.name!r}")
            if (sc.width, sc.height) != (rc.width, rc.height):
                issues.append(
                    f"channel[{ci}] ({rc.name}) size {sc.width}x{sc.height} != {rc.width}x{rc.height}"
                )
            if sc.visible != rc.visible:
                issues.append(
                    f"channel[{ci}] ({rc.name}) visible {sc.visible} != {rc.visible}"
                )
            if abs(sc.opacity - rc.opacity) > 0.02:
                issues.append(
                    f"channel[{ci}] ({rc.name}) opacity {sc.opacity:.3f} != {rc.opacity:.3f}"
                )
            if not sc.has_valid_pixels or sc.pixels is None:
                issues.append(
                    f"channel[{ci}] ({rc.name}) missing or corrupt pixel tile hierarchy"
                )
            elif rc.pixels is not None:
                if sc.pixels.shape != rc.pixels.shape:
                    issues.append(
                        f"channel[{ci}] ({rc.name}) pixel shape {sc.pixels.shape} != {rc.pixels.shape}"
                    )
                else:
                    c_mae = float(
                        np.mean(
                            np.abs(
                                sc.pixels.astype(np.float64)
                                - rc.pixels.astype(np.float64)
                            )
                        )
                    )
                    if c_mae > 8.0:
                        issues.append(
                            f"channel[{ci}] ({rc.name}) pixel payload mismatch (MAE={c_mae:.2f})"
                        )

    # Guides: compare exact coordinates and orientations when present in reference
    if ref.guides != sub.guides:
        issues.append(f"guides {list(sub.guides)} != {list(ref.guides)}")

    # Paths: compare explicit cubic Bézier segments (anchors + handles) across legacy & v018+
    if ref.paths:
        if len(sub.paths) != len(ref.paths):
            issues.append(f"path count {len(sub.paths)} != {len(ref.paths)}")
        else:
            for sp, rp in zip(sub.paths, ref.paths, strict=True):
                if sp.name != rp.name:
                    issues.append(f"path name {sp.name!r} != {rp.name!r}")
                if sp.stroke_count != rp.stroke_count or len(sp.strokes) != len(
                    rp.strokes
                ):
                    issues.append(
                        f"path {rp.name!r} strokes {sp.stroke_count} != {rp.stroke_count}"
                    )
                else:
                    for sidx, (ss, rs) in enumerate(
                        zip(sp.strokes, rp.strokes, strict=True)
                    ):
                        if ss.closed != rs.closed:
                            issues.append(
                                f"path {rp.name!r}[{sidx}] closed {ss.closed} != {rs.closed}"
                            )
                        if rs.segments:
                            if len(ss.segments) != len(rs.segments):
                                issues.append(
                                    f"path {rp.name!r}[{sidx}] segments {len(ss.segments)} != {len(rs.segments)}"
                                )
                            else:
                                for seg_i, (s_seg, r_seg) in enumerate(
                                    zip(ss.segments, rs.segments, strict=True)
                                ):
                                    if any(
                                        abs(s_pt[0] - r_pt[0]) > 0.5
                                        or abs(s_pt[1] - r_pt[1]) > 0.5
                                        for s_pt, r_pt in zip(s_seg, r_seg, strict=True)
                                    ):
                                        issues.append(
                                            f"path {rp.name!r}[{sidx}].seg[{seg_i}] {s_seg} != {r_seg}"
                                        )
                                        break
                        elif len(ss.points) != len(rs.points):
                            issues.append(
                                f"path {rp.name!r}[{sidx}] points {len(ss.points)} != {len(rs.points)}"
                            )
                        else:
                            for pidx, ((sx, sy), (rx, ry)) in enumerate(
                                zip(ss.points, rs.points, strict=True)
                            ):
                                if abs(sx - rx) > 0.5 or abs(sy - ry) > 0.5:
                                    issues.append(
                                        f"path {rp.name!r}[{sidx}].pt[{pidx}] ({sx},{sy}) != ({rx},{ry})"
                                    )
                                    break

    # Resolution: required whenever reference specifies resolution (reject non-finite values)
    if ref.resolution_x is not None:
        if sub.resolution_x is None or sub.resolution_y is None:
            issues.append(
                f"missing XCF resolution property (expected {ref.resolution_x}x{ref.resolution_y})"
            )
        elif not (math.isfinite(sub.resolution_x) and math.isfinite(sub.resolution_y)):
            issues.append(
                f"non-finite XCF resolution ({sub.resolution_x},{sub.resolution_y})"
            )
        elif (
            abs(sub.resolution_x - ref.resolution_x) > 0.5
            or abs(sub.resolution_y - (ref.resolution_y or 0.0)) > 0.5
        ):
            issues.append(
                f"resolution ({sub.resolution_x},{sub.resolution_y}) != ({ref.resolution_x},{ref.resolution_y})"
            )

    # Comment / user parasites: require matching content whenever present in reference
    if "gimp-comment" in ref.parasite_data:
        ref_c = ref.parasite_data["gimp-comment"].rstrip(b"\x00")
        sub_c = sub.parasite_data.get("gimp-comment", b"").rstrip(b"\x00")
        if sub_c != ref_c:
            issues.append(f"gimp-comment parasite {sub_c!r} != {ref_c!r}")

    summary = {
        "sub_version": sub.version,
        "ref_version": ref.version,
        "layers": len(ref.layers),
        "sub_layers": len(sub.layers),
        "paths": len(sub.paths),
        "guides": len(sub.guides),
    }
    if issues:
        return False, "; ".join(issues[:8]), summary
    return True, f"XCF structure match ({len(ref.layers)} layers)", summary


def compare_psd_structure(
    sub_path: Path, ref_path: Path
) -> tuple[bool, str, dict[str, Any]]:
    """Compare PSD header, Unicode `luni` layer names, group roles, blend modes, bounds, and data."""
    if not sub_path.is_file():
        return False, f"candidate PSD missing: {sub_path.name}", {}
    try:
        sub = parse_psd(sub_path)
    except Exception as exc:  # noqa: BLE001
        return False, f"invalid candidate PSD: {exc}", {}
    ref = parse_psd(ref_path)

    issues: list[str] = []
    if (sub.width, sub.height) != (ref.width, ref.height):
        issues.append(f"PSD size {sub.width}x{sub.height} != {ref.width}x{ref.height}")
    if sub.color_mode != ref.color_mode:
        issues.append(f"PSD color_mode {sub.color_mode} != {ref.color_mode}")
    if sub.depth != ref.depth:
        issues.append(f"PSD depth {sub.depth} != {ref.depth}")
    if sub.channels != ref.channels:
        issues.append(f"PSD merged channel count {sub.channels} != {ref.channels}")
    if ref.resolution_x is not None and ref.resolution_y is not None:
        rx, ry = ref.resolution_x, ref.resolution_y
        non_default_res = abs(rx - 72.0) > 1.5 or abs(ry - 72.0) > 1.5
        if sub.resolution_x is None or sub.resolution_y is None:
            if non_default_res:
                issues.append(
                    f"PSD missing non-default resolution ({rx:.1f}x{ry:.1f} DPI)"
                )
        else:
            tol_x = max(2.5, 0.015 * rx)
            tol_y = max(2.5, 0.015 * ry)
            if abs(sub.resolution_x - rx) > tol_x or abs(sub.resolution_y - ry) > tol_y:
                issues.append(
                    f"PSD resolution ({sub.resolution_x:.1f}x{sub.resolution_y:.1f} DPI) "
                    f"!= ({rx:.1f}x{ry:.1f} DPI)"
                )
    if ref.guides:
        if len(sub.guides) != len(ref.guides):
            issues.append(f"PSD guides {list(sub.guides)} != {list(ref.guides)}")
        else:
            for (sp, sd), (rp, rd) in zip(sub.guides, ref.guides, strict=True):
                if sd != rd or abs(sp - rp) > 1:
                    issues.append(
                        f"PSD guides {list(sub.guides)} != {list(ref.guides)}"
                    )
                    break
    if ref.icc_profile is not None:
        if sub.icc_profile is None:
            issues.append("PSD dropped embedded ICC color profile resource (1039)")
        else:
            ok_icc, msg_icc = _compare_icc_profiles(sub.icc_profile, ref.icc_profile)
            if not ok_icc:
                issues.append(f"PSD ICC profile mismatch: {msg_icc}")
    if not sub.has_merged_image or sub.merged_image is None:
        issues.append("PSD missing decoded merged composite image data")
    elif ref.merged_image is not None:
        # Compare all decoded merged composite channels independently of GIMP layered reload
        if sub.merged_image.shape != ref.merged_image.shape:
            issues.append(
                f"PSD merged image shape {sub.merged_image.shape} != {ref.merged_image.shape}"
            )
        else:
            s_m = sub.merged_image.astype(np.float64)
            r_m = ref.merged_image.astype(np.float64)
            m_mae = float(np.mean(np.abs(s_m - r_m)))
            if m_mae > 8.0:
                issues.append(f"PSD merged composite pixel mismatch (MAE={m_mae:.2f})")
    if len(sub.layers) != len(ref.layers):
        issues.append(f"PSD layer count {len(sub.layers)} != {len(ref.layers)}")
    else:
        for i, (sl, rl) in enumerate(zip(sub.layers, ref.layers, strict=True)):
            if sl.group_role != rl.group_role:
                issues.append(
                    f"PSD layer[{i}] group_role {sl.group_role!r} != {rl.group_role!r}"
                )
            # Ignore synthetic display text on closing group dividers (`lsct == 3`)
            if rl.group_role != "group_close" and sl.name != rl.name:
                issues.append(f"PSD layer[{i}] name {sl.name!r} != {rl.name!r}")
            if rl.group_role == "layer":
                if sl.blend_key != rl.blend_key:
                    issues.append(
                        f"PSD layer[{i}] ({rl.name}) blend_key {sl.blend_key!r} != {rl.blend_key!r}"
                    )
                if abs(sl.opacity - rl.opacity) > 3:
                    issues.append(
                        f"PSD layer[{i}] ({rl.name}) opacity {sl.opacity} != {rl.opacity}"
                    )
                if sl.visible != rl.visible:
                    issues.append(
                        f"PSD layer[{i}] ({rl.name}) visible {sl.visible} != {rl.visible}"
                    )
                if (sl.top, sl.left, sl.bottom, sl.right) != (
                    rl.top,
                    rl.left,
                    rl.bottom,
                    rl.right,
                ):
                    issues.append(
                        f"PSD layer[{i}] ({rl.name}) bounds {(sl.top, sl.left, sl.bottom, sl.right)} "
                        f"!= {(rl.top, rl.left, rl.bottom, rl.right)}"
                    )
                if rl.has_mask != sl.has_mask:
                    issues.append(
                        f"PSD layer[{i}] ({rl.name}) has_mask {sl.has_mask} != {rl.has_mask}"
                    )
                if sl.channel_data_bytes <= 0:
                    issues.append(f"PSD layer[{i}] ({rl.name}) empty channel data")
                else:
                    # Compare every decoded layer channel plane (RGB, alpha, and user mask)
                    # independently of the merged image so masked-out editable RGB cannot be discarded.
                    scale = 256.0 if ref.depth == 16 else 1.0
                    for cid, r_ch in rl.channels.items():
                        s_ch = sl.channels.get(cid)
                        if s_ch is None:
                            issues.append(
                                f"PSD layer[{i}] ({rl.name}) missing channel {cid}"
                            )
                            break
                        if s_ch.shape != r_ch.shape:
                            issues.append(
                                f"PSD layer[{i}] ({rl.name}) channel {cid} shape {s_ch.shape} != {r_ch.shape}"
                            )
                            break
                        c_mae = (
                            float(
                                np.mean(
                                    np.abs(
                                        s_ch.astype(np.float64)
                                        - r_ch.astype(np.float64)
                                    )
                                )
                            )
                            / scale
                        )
                        if c_mae > 8.0:
                            issues.append(
                                f"PSD layer[{i}] ({rl.name}) channel {cid} pixel mismatch (MAE={c_mae:.2f})"
                            )
                            break
    summary = {"layers": len(ref.layers), "sub_layers": len(sub.layers)}
    if issues:
        return False, "; ".join(issues[:6]), summary
    return True, f"PSD structure match ({len(ref.layers)} layers)", summary


def compare_pdfs(sub_path: Path, ref_path: Path) -> tuple[bool, str, dict[str, Any]]:
    """Parse both PDFs with Poppler+Cairo, verify page count & geometry, and compare rendered pages."""
    if not sub_path.is_file():
        return False, f"candidate PDF missing: {sub_path.name}", {}
    if sub_path.stat().st_size > MAX_PROJECT_BYTES:
        return False, f"candidate PDF exceeds {MAX_PROJECT_BYTES} bytes", {}

    helper = """
import json, sys
from pathlib import Path
import cairo
import gi
gi.require_version("Poppler", "0.18")
from gi.repository import Poppler

pdf_path = Path(sys.argv[1]).resolve()
out_dir = Path(sys.argv[2])
doc = Poppler.Document.new_from_file(pdf_path.as_uri(), None)
n = doc.get_n_pages()
pages = []
dpi = 96.0
scale = dpi / 72.0
for idx in range(min(n, 8)):
    page = doc.get_page(idx)
    w, h = page.get_size()
    pw = max(1, int(round(w * scale)))
    ph = max(1, int(round(h * scale)))
    if pw * ph > 4096 * 4096:
        raise ValueError(f"PDF page {idx} exceeds pixel limit ({pw}x{ph})")
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, pw, ph)
    ctx = cairo.Context(surf)
    ctx.set_source_rgb(1.0, 1.0, 1.0)
    ctx.paint()
    ctx.scale(scale, scale)
    page.render(ctx)
    png_out = out_dir / f"page_{idx}.png"
    surf.write_to_png(str(png_out))
    pages.append({"width_pt": round(w, 2), "height_pt": round(h, 2), "png": str(png_out)})
print(json.dumps({"n_pages": n, "pages": pages}))
"""
    with tempfile.TemporaryDirectory(prefix="pdfcmp_") as td:
        sub_dir = Path(td) / "sub"
        ref_dir = Path(td) / "ref"
        sub_dir.mkdir()
        ref_dir.mkdir()

        def _render(pdf: Path, out: Path) -> tuple[bool, dict[str, Any] | str]:
            try:
                p = subprocess.run(
                    ["/usr/bin/python3", "-I", "-c", helper, str(pdf), str(out)],
                    capture_output=True,
                    text=True,
                    errors="replace",
                    timeout=30,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                return False, f"PDF render timed out after 30s ({pdf.name})"
            if p.returncode != 0:
                return False, (p.stderr or p.stdout).strip()[-240:]
            try:
                return True, json.loads(p.stdout)
            except json.JSONDecodeError as exc:
                return False, f"PDF render helper returned invalid JSON: {exc}"

        ref_ok, ref_res = _render(ref_path, ref_dir)
        if not ref_ok or not isinstance(ref_res, dict):
            return False, f"reference PDF render error: {ref_res}", {"ref_error": True}
        sub_ok, sub_res = _render(sub_path, sub_dir)
        if not sub_ok or not isinstance(sub_res, dict):
            return False, f"candidate PDF invalid/unreadable: {sub_res}", {}

        if sub_res["n_pages"] != ref_res["n_pages"] or sub_res["n_pages"] < 1:
            return (
                False,
                f"PDF page count {sub_res['n_pages']} != {ref_res['n_pages']}",
                {"sub_pages": sub_res["n_pages"], "ref_pages": ref_res["n_pages"]},
            )
        for idx, (sp, rp) in enumerate(
            zip(sub_res["pages"], ref_res["pages"], strict=True)
        ):
            if (
                abs(sp["width_pt"] - rp["width_pt"]) > 2.0
                or abs(sp["height_pt"] - rp["height_pt"]) > 2.0
            ):
                return (
                    False,
                    f"PDF page {idx} size {sp['width_pt']}x{sp['height_pt']}pt != {rp['width_pt']}x{rp['height_pt']}pt",
                    {},
                )
            ok, msg, im = compare_images(
                Path(sp["png"]), Path(rp["png"]), preset="vector"
            )
            if not ok:
                return False, f"PDF page {idx} render mismatch: {msg}", im
        return (
            True,
            f"PDF match ({ref_res['n_pages']} page(s))",
            {"pages": ref_res["n_pages"]},
        )


def _bounded_parse_candidate_json(text: str) -> tuple[bool, Any]:
    """Parse candidate JSON safely with size, digit, and recursion limits (never raises)."""
    if len(text.encode("utf-8", errors="ignore")) > MAX_JSON_BYTES:
        return False, "candidate JSON exceeds 1 MiB limit"

    def _safe_int(s: str) -> int:
        if len(s) > MAX_JSON_DIGITS:
            raise ValueError(f"integer token exceeds {MAX_JSON_DIGITS} digits")
        return int(s)

    def _safe_float(s: str) -> float:
        if len(s) > MAX_JSON_DIGITS:
            raise ValueError(f"float token exceeds {MAX_JSON_DIGITS} digits")
        val = float(s)
        if not math.isfinite(val):
            raise ValueError("non-finite float")
        return val

    def _safe_const(s: str) -> float:
        raise ValueError(f"non-standard JSON constant {s!r}")

    def _no_dup_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, v in pairs:
            if k in out:
                raise ValueError(f"duplicate JSON key {k!r}")
            out[k] = v
        return out

    try:
        obj = json.loads(
            text,
            parse_int=_safe_int,
            parse_float=_safe_float,
            parse_constant=_safe_const,
            object_pairs_hook=_no_dup_pairs,
        )
    except (
        json.JSONDecodeError,
        ValueError,
        OverflowError,
        RecursionError,
        TypeError,
    ) as exc:
        return False, f"candidate JSON invalid: {type(exc).__name__}: {str(exc)[:180]}"
    return True, obj


def compare_json_reports(
    sub_text: str,
    ref_text: str,
    *,
    rel_tol: float = 0.02,
    abs_tol: float = 0.015,
    field_abs_tols: dict[str, float] | None = None,
) -> tuple[bool, str]:
    """Compare JSON measurement reports safely with metric-specific numeric tolerances."""
    ok_parse, sub_obj = _bounded_parse_candidate_json(sub_text)
    if not ok_parse:
        return False, str(sub_obj)
    ref_obj = json.loads(ref_text)
    f_tols = field_abs_tols or {}
    issues: list[str] = []

    def _walk(path: str, key: str, a: Any, b: Any, depth: int) -> None:
        if depth > MAX_JSON_DEPTH:
            issues.append(f"{path}: nesting exceeds {MAX_JSON_DEPTH}")
            return
        if isinstance(b, dict):
            if not isinstance(a, dict):
                issues.append(f"{path}: expected dict, got {type(a).__name__}")
                return
            for k, bv in b.items():
                if k not in a:
                    issues.append(f"{path}.{k}: missing key")
                else:
                    _walk(f"{path}.{k}", k, a[k], bv, depth + 1)
        elif isinstance(b, list):
            if not isinstance(a, list) or len(a) != len(b):
                issues.append(
                    f"{path}: list length {len(a) if isinstance(a, list) else type(a).__name__} != {len(b)}"
                )
                return
            for i, (av, bv) in enumerate(zip(a, b, strict=True)):
                _walk(f"{path}[{i}]", key, av, bv, depth + 1)
        elif isinstance(b, bool):
            if a is not b:
                issues.append(f"{path}: {a!r} != {b!r}")
        elif isinstance(b, (int, float)):
            if not isinstance(a, (int, float)) or isinstance(a, bool):
                issues.append(f"{path}: expected number, got {a!r}")
                return
            try:
                fa = float(a)
                fb = float(b)
            except (OverflowError, ValueError):
                issues.append(f"{path}: numeric overflow")
                return
            tol = f_tols.get(key, abs_tol)
            if not math.isfinite(fa) or not math.isclose(
                fa, fb, rel_tol=rel_tol, abs_tol=tol
            ):
                issues.append(f"{path}: {a} != {b} (rel_tol={rel_tol}, abs_tol={tol})")
        else:
            if a != b:
                issues.append(f"{path}: {a!r} != {b!r}")

    _walk("$", "", sub_obj, ref_obj, 0)
    if issues:
        return False, "; ".join(issues[:8])
    return True, "JSON metrics match"
