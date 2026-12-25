"""Rasterises plot outputs (SVG, PDF, PostScript) and compares the images, so that a plot matches
when it draws the same picture, whatever the order and grouping of its drawing commands."""

from __future__ import annotations

import io
import os
import shutil
import stat
import subprocess
import tempfile

import numpy as np
from PIL import Image

from .contracts import EvaluationError

MAX_PLOT_BYTES = 512 << 20  # 512 MiB cap on any candidate plot input file


class PageCountMismatch(ValueError):
    """Raised when a rendered plot has a different page count than expected."""

    def __init__(self, expected: int, got: int, at_least: bool = False):
        self.expected = expected
        self.got = got
        self.at_least = at_least
        msg = (
            f"{expected} pages expected, got at least {got}"
            if at_least
            else f"{expected} pages expected, got {got}"
        )
        super().__init__(msg)


class PageSizeMismatch(ValueError):
    """Raised when a rendered plot page has different dimensions than expected."""

    def __init__(self, page: int, expected: tuple[int, int], got: tuple[int, int]):
        self.page = page
        self.expected = expected
        self.got = got
        super().__init__(
            f"page {page}: size {expected[0]}x{expected[1]} px expected, got {got[0]}x{got[1]}"
        )


DPI = 100
INK = 64  # levels (0-255) an antialiased edge pixel may differ by within 1 px
COLOR_TOL = 16  # levels (0-255) a stable interior or background pixel may differ by at the same coordinate
FLAT_VAR = 8  # max channel spread across a 5x5 neighbourhood for a pixel to count as stable interior/background
MAX_MISMATCH = 0.01  # share of the drawn pixels allowed to differ
MAX_COLOR_MISMATCH = 0.01  # share of stable interior/background pixels allowed to differ beyond COLOR_TOL
BLOCK = 8  # pixels (2 mm at 100 dpi): a block this size with ...
MAX_IN_BLOCK = (
    6  # ... this many differing pixels is a local difference (a missing or wrong label)
)
MIN_INK_CHECK = (
    200  # minimum reference core ink pixels before checking spatial/continuity parity
)
MIN_STROKE_CHECK = (
    MIN_INK_CHECK // 4
)  # minimum connected/bridge stroke pixels (inside a page with >= MIN_INK_CHECK core ink) before checking stroke continuity
CORE_INK = (
    48  # contrast threshold for clearly drawn reference ink (excludes 1 px AA halos)
)
CORE_INK_CAND = (
    32  # candidate contrast threshold (allows COLOR_TOL headroom below CORE_INK)
)
MIN_INK_COVERAGE = (
    0.85  # share of reference core ink (and connected strokes) covered within 1 px
)
MIN_BRIDGE_COVERAGE = 0.80  # share of continuous reference strokes (>= 3 px span) keeping >= 3 px continuity
AA_SUM_REL = 0.35  # relative 5x5 integrated ink tolerance for subpixel antialiasing redistribution
STROKE_COLOR_TOL = 18.0  # coverage-independent 5x5 chromatic direction tolerance (0-255) on core foreground strokes
MAX_STROKE_COLOR_MISMATCH = 0.03  # share of matched core foreground pixels allowed to shift hue beyond STROKE_COLOR_TOL
INK_MASS_MIN = (
    0.82  # minimum page ink-mass / integrated-alpha ratio when peak contrast also drops
)
INK_MASS_MAX = (
    1.22  # maximum page ink-mass / integrated-alpha ratio when peak contrast also rises
)
MIN_INK_MASS = (
    50 * 255.0
)  # minimum page ink/alpha sum before checking global contrast/opacity conservation
TILE_SHAPE_BLK = (
    16  # coarse tile size (px) for consistent-shift [1,4,6,4,1]/16 shape matching
)
TILE_SHAPE_TOL = (
    0.18  # max 1 - cos_sim allowed on an active 16x16 _blur5 tile across AA methods
)
TILE_MIN_INK = (
    350.0  # minimum smoothed 16x16 tile ink mass so small labels are always gated
)
ISOLATED_TILE_BLK = (
    8  # fine tile size (px) for isolated glyph substitutions in aligned surroundings
)
ISOLATED_TILE_TOL = (
    0.08  # max 1 - cos_sim at global shift when the surrounding 40x40 ring matches
)
ISOLATED_MIN_INK = 200.0  # minimum smoothed 8x8 tile ink mass for fine glyph check
ISOLATED_RING_PAD = 16  # surrounding frame width (px) around each suspect 8x8 tile
ISOLATED_RING_MIN_PX = (
    20  # minimum drawn pixels in surrounding frame to confirm alignment
)
ISOLATED_RING_EXACT = (
    0.50  # share of surrounding drawn pixels matching raw at integer shift
)
MIN_RUN_LEN = 15  # minimum contiguous horizontal/vertical core run (px) for continuity
MAX_PAGE_PIXELS = 64_000_000  # safety cap when pages() is called without expected_sizes
# The renderers parse submitted files; when the verifier runs as root they run as an
# unprivileged user of their own on a private copy of the file. It is not the submission's user
# (verify.UID): a process the submission left behind cannot read or change a renderer's files,
# and stopping the submission's processes does not stop a renderer.
RENDER_UID = 10002


def _run(argv: list[str]) -> None:
    """Runs a renderer, as RENDER_UID when the verifier is root. A renderer that cannot be
    started at all is the verifier's failure (EvaluationError), not the plot's."""
    as_user = {"user": RENDER_UID, "group": RENDER_UID, "extra_groups": []}
    try:
        subprocess.run(
            argv,
            check=True,
            capture_output=True,
            timeout=600,
            **(as_user if os.geteuid() == 0 else {}),
        )
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        raise
    except OSError as e:
        raise EvaluationError(f"renderer {argv[0]} could not be started: {e}") from e


def pages(
    path: str,
    kind: str,
    *,
    max_pages: int | None = None,
    expected_pages: int | None = None,
    expected_sizes: list[tuple[int, int]] | None = None,
    preserve_alpha: bool = False,
) -> list[np.ndarray]:
    """RGB (height x width x 3) or RGBA (height x width x 4, when `preserve_alpha=True` on SVG)
    images of the pages of an SVG, PDF or PS file; raises on unreadable input, PageCountMismatch
    if the page count does not match `expected_pages` or exceeds `max_pages` (checked before
    decoding PNGs), PageSizeMismatch if a rendered PNG header's dimensions do not match
    `expected_sizes` (checked before decoding pixels), or EvaluationError if a renderer cannot
    be started."""
    st = os.lstat(path)
    if not stat.S_ISREG(st.st_mode):
        raise ValueError("plot is not a regular file")
    if st.st_size > MAX_PLOT_BYTES:
        raise ValueError(
            f"plot exceeds maximum size ({st.st_size} > {MAX_PLOT_BYTES} bytes)"
        )
    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, "in." + kind)
        shutil.copyfile(path, src)
        if os.geteuid() == 0:
            for x in (d, src):
                os.chown(x, RENDER_UID, RENDER_UID)
        path = src
        capped = False
        if kind == "svg":
            out = os.path.join(d, "p-1.png")
            cmd = [
                "rsvg-convert",
                "--dpi-x",
                str(DPI),
                "--dpi-y",
                str(DPI),
            ]
            if not preserve_alpha:
                cmd += ["-b", "white"]
            cmd += ["-o", out, path]
            _run(cmd)
        elif kind == "pdf":
            cmd = ["pdftoppm", "-r", str(DPI)]
            if max_pages is not None and max_pages >= 0:
                cmd += ["-f", "1", "-l", str(max_pages + 1)]
                capped = True
            cmd += ["-png", path, os.path.join(d, "p")]
            _run(cmd)
        elif kind == "ps":
            cmd = [
                "gs",
                "-q",
                "-dSAFER",
                "-dBATCH",
                "-dNOPAUSE",
                "-sDEVICE=png16m",
                f"-r{DPI}",
                f"-sOutputFile={d}/p-%d.png",
            ]
            if max_pages is not None and max_pages >= 0:
                cap = max_pages + 1
                cmd += [
                    "-dFirstPage=1",
                    f"-dLastPage={cap}",
                    "-c",
                    f"<</EndPage {{ exch dup {cap} ge {{ pop pop quit }} if pop 2 ne }}>> setpagedevice",
                    "-f",
                ]
                capped = True
            cmd.append(path)
            _run(cmd)
        else:
            raise ValueError(kind)
        files = sorted(
            (f for f in os.listdir(d) if f.endswith(".png")),
            key=lambda f: int(f.rsplit("-", 1)[1].split(".")[0]),
        )
        if expected_pages is not None and len(files) != expected_pages:
            raise PageCountMismatch(
                expected_pages,
                len(files),
                at_least=capped
                and max_pages is not None
                and len(files) == max_pages + 1,
            )
        if max_pages is not None and len(files) > max_pages:
            raise PageCountMismatch(max_pages, len(files), at_least=True)
        out_pages: list[np.ndarray] = []
        for idx, f in enumerate(files):
            with Image.open(os.path.join(d, f)) as im:
                if im.format != "PNG":
                    raise ValueError(
                        f"rendered page {idx + 1} is not PNG ({im.format})"
                    )
                gw, gh = im.size
                if expected_sizes is not None and idx < len(expected_sizes):
                    ew, eh = expected_sizes[idx]
                    if abs(eh - gh) > 1 or abs(ew - gw) > 1:
                        raise PageSizeMismatch(idx + 1, (ew, eh), (gw, gh))
                elif gw * gh > MAX_PAGE_PIXELS:
                    raise ValueError(
                        f"page {idx + 1}: size {gw}x{gh} px exceeds pixel limit"
                    )
                out_pages.append(
                    _rgba(im) if (kind == "svg" and preserve_alpha) else _rgb(im)
                )
        return out_pages


def _rgb(im: Image.Image) -> np.ndarray:
    """RGB pixels, transparency composited on white (as rsvg-convert -b white does)."""
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        bg = Image.new("RGBA", im.size, (255, 255, 255, 255))
        im = Image.alpha_composite(bg, im)
    return np.asarray(im.convert("RGB"), dtype=np.int16)


def _rgba(im: Image.Image) -> np.ndarray:
    """RGBA pixels preserving the alpha channel for transparency-sensitive SVG comparisons."""
    return np.asarray(im.convert("RGBA"), dtype=np.int16)


_DARK_BG = (20, 20, 20)
_WHITE_BG = (255, 255, 255)


def composite_rgba(img: np.ndarray, bg: tuple[int, int, int]) -> np.ndarray:
    """Composite an RGBA (H, W, 4) image over a solid RGB background; pass RGB through."""
    if img.ndim == 3 and img.shape[-1] == 3:
        return img
    rgb = img[..., :3].astype(np.int32)
    alpha = img[..., 3:4].astype(np.int32)
    bg_arr = np.array(bg, dtype=np.int32).reshape(1, 1, 3)
    return ((rgb * alpha + bg_arr * (255 - alpha) + 127) // 255).astype(np.int16)


def _diff(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Per pixel, the largest difference of any colour channel."""
    return np.abs(a - b).max(axis=-1)


def _nearest(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """For each pixel of a, the smallest difference to b's pixels within one pixel of it."""
    p = np.pad(b, ((1, 1), (1, 1), (0, 0)), mode="edge")
    h, w = a.shape[:2]
    return np.min(
        [_diff(a, p[i : i + h, j : j + w]) for i in range(3) for j in range(3)], axis=0
    )


def _background(a: np.ndarray) -> np.ndarray:
    """The most common colour of an image."""
    c = a.clip(0, 255).astype(np.int64)
    key = (c[..., 0] << 16 | c[..., 1] << 8 | c[..., 2]).ravel()
    k = int(np.bincount(key).argmax())
    return np.array([k >> 16 & 255, k >> 8 & 255, k & 255], dtype=np.int16)


def _stable_mask(a: np.ndarray) -> np.ndarray:
    """Pixels whose 5x5 neighbourhood in `a` is uniform within FLAT_VAR (stable interiors and
    backgrounds, at least 2 pixels away from any drawn edge so a 1 px shift or 1 px AA halo
    does not touch them). Computed via separable 1D 5-tap horizontal and vertical min/max."""
    h, w = a.shape[:2]
    ph = np.pad(a, ((0, 0), (2, 2), (0, 0)), mode="edge")
    h_lo = ph[:, 0:w].copy()
    h_hi = ph[:, 0:w].copy()
    for dx in range(1, 5):
        sl = ph[:, dx : dx + w]
        np.minimum(h_lo, sl, out=h_lo)
        np.maximum(h_hi, sl, out=h_hi)
    pv_lo = np.pad(h_lo, ((2, 2), (0, 0), (0, 0)), mode="edge")
    pv_hi = np.pad(h_hi, ((2, 2), (0, 0), (0, 0)), mode="edge")
    lo = pv_lo[0:h, :].copy()
    hi = pv_hi[0:h, :].copy()
    for dy in range(1, 5):
        np.minimum(lo, pv_lo[dy : dy + h, :], out=lo)
        np.maximum(hi, pv_hi[dy : dy + h, :], out=hi)
    return (hi - lo).max(axis=-1) <= FLAT_VAR


def color_mismatch_map(a: np.ndarray, b: np.ndarray) -> tuple[np.ndarray, int]:
    """Stable interior/background pixels of `a` whose same-coordinate colour in `b` differs
    by more than COLOR_TOL, and the count of stable pixels."""
    stable = _stable_mask(a)
    bad = stable & (_diff(a, b) > COLOR_TOL)
    return bad, int(stable.sum())


def _sum5x5(arr: np.ndarray) -> np.ndarray:
    """Separable 5x5 sum over an (H, W, C) int32 array."""
    h, w = arr.shape[:2]
    p = np.pad(arr, ((2, 2), (2, 2), (0, 0)), mode="edge")
    v = (
        p[0:h, :]
        + p[1 : h + 1, :]
        + p[2 : h + 2, :]
        + p[3 : h + 3, :]
        + p[4 : h + 4, :]
    )
    return (
        v[:, 0:w]
        + v[:, 1 : w + 1]
        + v[:, 2 : w + 2]
        + v[:, 3 : w + 3]
        + v[:, 4 : w + 4]
    )


def _env3x3_err(sa: np.ndarray, sb: np.ndarray) -> np.ndarray:
    """Per-pixel max channel distance of `sa` outside the 3x3 min/max envelope of `sb`."""
    h, w = sa.shape[:2]
    p = np.pad(sb, ((1, 1), (1, 1), (0, 0)), mode="edge")
    v_lo = np.minimum(p[0:h, :], np.minimum(p[1 : h + 1, :], p[2 : h + 2, :]))
    v_hi = np.maximum(p[0:h, :], np.maximum(p[1 : h + 1, :], p[2 : h + 2, :]))
    lo = np.minimum(v_lo[:, 0:w], np.minimum(v_lo[:, 1 : w + 1], v_lo[:, 2 : w + 2]))
    hi = np.maximum(v_hi[:, 0:w], np.maximum(v_hi[:, 1 : w + 1], v_hi[:, 2 : w + 2]))
    return np.maximum(np.maximum(0, lo - sa), np.maximum(0, sa - hi)).max(axis=-1)


def _normalize_outer_bg_border(img: np.ndarray) -> np.ndarray:
    """For RGBA rasters with an opaque uniform background, normalize fractional canvas-edge
    alpha rounding on the outermost 1-pixel border (e.g. rsvg-convert rounding 297 mm at
    100 dpi to 1169.29 px) when both the border pixel RGB and its interior neighbour match
    the opaque background. Transparent backgrounds and foreground edge marks are untouched."""
    if img.ndim != 3 or img.shape[-1] != 4 or img.shape[0] < 3 or img.shape[1] < 3:
        return img
    interior = img[1:-1, 1:-1]
    opaque_int = interior[..., 3] >= 255 - COLOR_TOL
    if float(opaque_int.mean()) < 0.5:
        return img
    bg_rgb = _background(interior[..., :3])
    out = img.copy()
    for border, adj in (
        (out[0, :], out[1, :]),
        (out[-1, :], out[-2, :]),
        (out[:, 0], out[:, 1]),
        (out[:, -1], out[:, -2]),
    ):
        adj_bg = (adj[..., 3] >= 255 - COLOR_TOL) & (
            _diff(adj[..., :3], bg_rgb) <= COLOR_TOL
        )
        b_bg = _diff(border[..., :3], bg_rgb) <= COLOR_TOL
        mask = adj_bg & b_bg & (border[..., 3] > 0)
        border[mask, 3] = 255
    return out


def _stroke_color_bad_mask(
    a: np.ndarray,
    b: np.ndarray,
    bg_a: np.ndarray,
    bg_b: np.ndarray,
    matched_core: np.ndarray,
    max3_a: np.ndarray,
    max3_b: np.ndarray,
) -> np.ndarray:
    """Symmetric, coverage-independent local 5x5 chromatic direction check on matched core
    stroke pixels. Because blending foreground `fg` over background `bg` by any coverage
    `alpha > 0` yields `bg - pixel = alpha * (bg - fg)`, the unit direction of the 5x5
    integrated ink vector `S = sum5x5(bg - img)` is invariant to antialiasing method and
    coverage scale (both forward and reverse, on horizontal, vertical, diagonal, and curved
    strokes), while majority or edge-side recoloring shifts `S`'s chromatic direction at
    every affected stroke pixel in both directions."""
    h, w = a.shape[:2]
    bad = np.zeros((h, w), dtype=bool)
    ys, xs = np.nonzero(matched_core)
    if not ys.size:
        return bad
    sa = _sum5x5(bg_a.astype(np.int32) - a.astype(np.int32)).astype(np.float32)
    sb = _sum5x5(bg_b.astype(np.int32) - b.astype(np.int32)).astype(np.float32)
    sa_pad = np.pad(sa, ((1, 1), (1, 1), (0, 0)), mode="edge")
    sb_pad = np.pad(sb, ((1, 1), (1, 1), (0, 0)), mode="edge")
    fg_scale = np.maximum(max3_a[ys, xs], max3_b[ys, xs]).astype(np.float32)

    def _dir_err(src: np.ndarray, dst_pad: np.ndarray) -> np.ndarray:
        vs = src[ys, xs]
        ns = np.linalg.norm(vs, axis=-1, keepdims=True)
        us = vs / np.maximum(ns, 1.0)
        best = np.full(ys.size, 255.0, dtype=np.float32)
        for dy in range(3):
            yy = ys + dy
            for dx in range(3):
                vd = dst_pad[yy, xs + dx]
                nd = np.linalg.norm(vd, axis=-1, keepdims=True)
                ud = vd / np.maximum(nd, 1.0)
                d = np.abs(us - ud).max(axis=-1) * fg_scale
                d = np.where((ns[:, 0] > 64.0) & (nd[:, 0] > 64.0), d, 0.0)
                np.minimum(best, d, out=best)
        return best

    err = np.maximum(_dir_err(sa, sb_pad), _dir_err(sb, sa_pad))
    bad[ys, xs] = err > STROKE_COLOR_TOL
    return bad


def _blur3(arr: np.ndarray) -> np.ndarray:
    """Separable [1, 2, 1]/4 2D binomial low-pass filter over an (H, W, C) float32 array."""
    h, w = arr.shape[:2]
    p = np.pad(arr, ((1, 1), (1, 1), (0, 0)), mode="edge")
    v = 0.25 * p[0:h, :] + 0.5 * p[1 : h + 1, :] + 0.25 * p[2 : h + 2, :]
    return 0.25 * v[:, 0:w] + 0.5 * v[:, 1 : w + 1] + 0.25 * v[:, 2 : w + 2]


def _half_pixel_shifts(img: np.ndarray) -> np.ndarray:
    """Return 25 subpixel-shifted views of an (H, W, C) float32 array for dy, dx in
    {-1.0, -0.5, 0.0, +0.5, +1.0}."""
    h, w = img.shape[:2]
    p = np.pad(img, ((1, 1), (1, 1), (0, 0)), mode="edge")
    rows = (
        p[0:h, :],
        0.5 * (p[0:h, :] + p[1 : h + 1, :]),
        p[1 : h + 1, :],
        0.5 * (p[1 : h + 1, :] + p[2 : h + 2, :]),
        p[2 : h + 2, :],
    )
    out = []
    for r in rows:
        out.append(r[:, 0:w])
        out.append(0.5 * (r[:, 0:w] + r[:, 1 : w + 1]))
        out.append(r[:, 1 : w + 1])
        out.append(0.5 * (r[:, 1 : w + 1] + r[:, 2 : w + 2]))
        out.append(r[:, 2 : w + 2])
    return np.stack(out, axis=0)


def _blur5(arr: np.ndarray) -> np.ndarray:
    """Separable [1, 4, 6, 4, 1]/16 2D binomial low-pass filter (two `_blur3` passes)."""
    return _blur3(_blur3(arr))


def _tile_shape_analysis(
    a: np.ndarray,
    b: np.ndarray,
    bg_a: np.ndarray,
    bg_b: np.ndarray,
) -> tuple[tuple[int, int, float] | None, np.ndarray]:
    """Two-scale consistent-shift binomial-smoothed shape matching:
    1. Coarse scale (`16x16` half-overlapping tiles on `_blur5` RGB ink across all 25
       half-pixel shifts in `[-1, +1]^2`): smooths away `NEAREST` vs `BOX`/`LANCZOS`
       sampling phase noise on identical labels/diagonals/arcs while catching large
       shape differences and producing `tile_aa_ok` for `mismatch_map`.
    2. Fine scale (`8x8` half-overlapping tiles on `_blur3` RGB ink at the single global
       dominant half-pixel shift `k*`): when a suspect tile (`1 - cos_sim > 0.08`,
       smoothed ink >= `200`) sits inside an already-aligned `40x40` surrounding ring
       (`>= 65%` of surrounding drawn pixels matching at `k*`), flags localized glyph
       substitutions (such as `R2 -> R1`, `10k -> 15k/18k/19k/1M`) symmetrically in both
       directions without false rejections on globally resampled `NEAREST` vs `BOX` text."""
    h, w = a.shape[:2]
    aa_ok = np.zeros((h, w), dtype=bool)
    if h < ISOLATED_TILE_BLK or w < ISOLATED_TILE_BLK:
        return None, aa_ok
    changed = _diff(a, b) > COLOR_TOL
    if not changed.any():
        return None, np.ones((h, w), dtype=bool)

    ink_a = (bg_a - a).astype(np.float32)
    ink_b = (bg_b - b).astype(np.float32)
    ia3 = _blur3(ink_a)
    ib3 = _blur3(ink_b)
    worst: tuple[int, int, float] | None = None

    # 1. Fine scale: isolated glyph substitutions inside aligned surrounding lettering.
    # Align by the single dominant integer shift in {-1, 0, +1}^2; only run the fine 8x8
    # check when both the page (>= 75%) and the suspect tile's 40x40 surrounding ring
    # (>= 80%) match closely at raw pixel level (`_diff <= 4`), cleanly separating exact-
    # rasterizer substitutions (R2 -> R1, 10k -> 15k/19k/1M) from global subpixel rolls
    # and NEAREST vs BOX/LANCZOS resampling.
    b_pad = np.pad(b, ((1, 1), (1, 1), (0, 0)), mode="edge")
    int_shifts = [b_pad[dy : dy + h, dx : dx + w] for dy in range(3) for dx in range(3)]
    k_int = int(np.argmin([np.abs(a - sb_i).sum() for sb_i in int_shifts]))
    b_int = int_shifts[k_int]
    diff_a = _diff(a, bg_a)
    diff_b_int = _diff(b_int, bg_b)
    drawn = (diff_a > CORE_INK_CAND) | (diff_b_int > CORE_INK_CAND)
    raw_exact = drawn & (_diff(a, b_int) <= 4)
    n_drawn = int(drawn.sum())
    page_raw_exact = float(raw_exact.sum()) / n_drawn if n_drawn else 1.0
    if page_raw_exact >= 0.75:
        ib3_int = _blur3((bg_b - b_int).astype(np.float32))
        ia3_mag = np.abs(ia3).max(axis=-1)
        ib3_mag = np.abs(ib3_int).max(axis=-1)
        fblk = ISOLATED_TILE_BLK
        for oy in (0, fblk // 2):
            for ox in (0, fblk // 2):
                hh = ((h - oy) // fblk) * fblk
                ww = ((w - ox) // fblk) * fblk
                if hh == 0 or ww == 0:
                    continue
                ny, nx = hh // fblk, ww // fblk
                ta = ia3[oy : oy + hh, ox : ox + ww].reshape(ny, fblk, nx, fblk, 3)
                tb = ib3_int[oy : oy + hh, ox : ox + ww].reshape(ny, fblk, nx, fblk, 3)
                ma = (
                    ia3_mag[oy : oy + hh, ox : ox + ww]
                    .reshape(ny, fblk, nx, fblk)
                    .sum(axis=(1, 3))
                )
                mb = (
                    ib3_mag[oy : oy + hh, ox : ox + ww]
                    .reshape(ny, fblk, nx, fblk)
                    .sum(axis=(1, 3))
                )
                active = np.maximum(ma, mb) >= ISOLATED_MIN_INK
                if not active.any():
                    continue
                ea2 = (ta * ta).sum(axis=(1, 3, 4))
                eb2 = (tb * tb).sum(axis=(1, 3, 4))
                dot = (ta * tb).sum(axis=(1, 3, 4))
                err = 1.0 - dot / np.sqrt(np.maximum(ea2 * eb2, 1.0))
                suspects = np.argwhere(active & (err > ISOLATED_TILE_TOL))
                for ty, tx in suspects:
                    y0 = oy + int(ty) * fblk
                    x0 = ox + int(tx) * fblk
                    ry0 = max(0, y0 - ISOLATED_RING_PAD)
                    ry1 = min(h, y0 + fblk + ISOLATED_RING_PAD)
                    rx0 = max(0, x0 - ISOLATED_RING_PAD)
                    rx1 = min(w, x0 + fblk + ISOLATED_RING_PAD)
                    ring_drawn = drawn[ry0:ry1, rx0:rx1].copy()
                    ring_exact = raw_exact[ry0:ry1, rx0:rx1].copy()
                    ring_drawn[
                        y0 - ry0 : y0 + fblk - ry0, x0 - rx0 : x0 + fblk - rx0
                    ] = False
                    ring_exact[
                        y0 - ry0 : y0 + fblk - ry0, x0 - rx0 : x0 + fblk - rx0
                    ] = False
                    n_rd = int(ring_drawn.sum())
                    if (
                        n_rd >= ISOLATED_RING_MIN_PX
                        and (int(ring_exact.sum()) / n_rd) >= ISOLATED_RING_EXACT
                    ):
                        e_val = float(err[ty, tx])
                        if worst is None or e_val > worst[2]:
                            worst = (y0, x0, e_val)

    # 2. Coarse scale: 16x16 _blur5 across all 25 half-pixel shifts.
    if h < TILE_SHAPE_BLK or w < TILE_SHAPE_BLK:
        return worst, aa_ok
    ia5 = _blur3(ia3)
    ib5 = _blur3(ib3)
    shifts_b5 = _half_pixel_shifts(ib5)
    ia5_mag = np.abs(ia5).max(axis=-1)
    ib5_mag = np.abs(ib5).max(axis=-1)
    blk = TILE_SHAPE_BLK
    for oy in (0, blk // 2):
        for ox in (0, blk // 2):
            hh = ((h - oy) // blk) * blk
            ww = ((w - ox) // blk) * blk
            if hh == 0 or ww == 0:
                continue
            ny, nx = hh // blk, ww // blk
            ch_tile = (
                changed[oy : oy + hh, ox : ox + ww]
                .reshape(ny, blk, nx, blk)
                .any(axis=(1, 3))
            )
            if not ch_tile.any():
                aa_ok[oy : oy + hh, ox : ox + ww] = True
                continue
            ta = ia5[oy : oy + hh, ox : ox + ww].reshape(ny, blk, nx, blk, 3)
            tb = shifts_b5[:, oy : oy + hh, ox : ox + ww].reshape(
                25, ny, blk, nx, blk, 3
            )
            ma = (
                ia5_mag[oy : oy + hh, ox : ox + ww]
                .reshape(ny, blk, nx, blk)
                .sum(axis=(1, 3))
            )
            mb = (
                ib5_mag[oy : oy + hh, ox : ox + ww]
                .reshape(ny, blk, nx, blk)
                .sum(axis=(1, 3))
            )
            active = ch_tile & (np.maximum(ma, mb) >= TILE_MIN_INK)
            ea2 = (ta * ta).sum(axis=(1, 3, 4))
            eb2 = (tb * tb).sum(axis=(2, 4, 5))
            dot = (ta[None] * tb).sum(axis=(2, 4, 5))
            best_cos = (dot / np.sqrt(np.maximum(ea2[None] * eb2, 1.0))).max(axis=0)
            ncc_err = 1.0 - best_cos
            if active.any():
                masked_err = np.where(active, ncc_err, 0.0)
                idx = np.unravel_index(np.argmax(masked_err), masked_err.shape)
                peak = float(masked_err[idx])
                if peak > TILE_SHAPE_TOL and (worst is None or peak > worst[2]):
                    worst = (oy + int(idx[0]) * blk, ox + int(idx[1]) * blk, peak)
            mass_ok = (mb >= 0.68 * ma) & (ma >= 0.68 * mb)
            good_tiles = (~ch_tile) | (
                (ncc_err <= TILE_SHAPE_TOL) & mass_ok & (np.maximum(ma, mb) >= 1.0)
            )
            if good_tiles.any():
                tile_px = np.repeat(np.repeat(good_tiles, blk, axis=0), blk, axis=1)
                aa_ok[oy : oy + hh, ox : ox + ww] |= tile_px
    return worst, aa_ok


def _check_stroke_run_continuity(
    core_a: np.ndarray,
    core_b: np.ndarray,
    diff_a: np.ndarray,
    diff_b: np.ndarray,
    page: int,
) -> str | None:
    """Verify continuity along individual horizontal and vertical core stroke runs
    (length >= `MIN_RUN_LEN` px) in both directions. Allows perpendicular or 1 px
    subpixel coverage redistribution (via 3x3 dilation of `diff > CORE_INK_CAND`)
    while rejecting continuous wires/traces broken into dashed segments or multi-pixel
    zero-ink gaps (which page-wide bridge ratios dilute on dense schematics)."""
    cov_b = _dilate3x3(diff_b > CORE_INK_CAND)
    cov_a = _dilate3x3(diff_a > CORE_INK_CAND)

    def _scan_axis(
        src_core: np.ndarray, dst_cov: np.ndarray, transposed: bool
    ) -> str | None:
        arr = src_core.T if transposed else src_core
        cov = dst_cov.T if transposed else dst_cov
        row_counts = arr.sum(axis=1)
        for r in np.flatnonzero(row_counts >= MIN_RUN_LEN):
            row = arr[r]
            padded = np.concatenate(([False], row, [False]))
            edges = np.flatnonzero(padded[1:] != padded[:-1])
            for k in range(0, len(edges), 2):
                s = int(edges[k])
                e = int(edges[k + 1])
                length = e - s
                if length < MIN_RUN_LEN:
                    continue
                # Exclude 1 px endpoints so a 1 px axial shift never registers as a break.
                inner_cov = cov[r, s + 1 : e - 1]
                missing = ~inner_cov
                n_miss = int(missing.sum())
                if n_miss == 0:
                    continue
                mp = np.concatenate(([False], missing, [False]))
                n_gaps = int(np.flatnonzero(mp[1:] & ~mp[:-1]).size)
                if n_gaps >= 2 or n_miss >= max(3, int(0.15 * length)):
                    first_off = int(np.flatnonzero(missing)[0]) + s + 1
                    y_px, x_px = (
                        (first_off, int(r)) if transposed else (int(r), first_off)
                    )
                    return (
                        f"page {page}: continuous stroke broken "
                        f"({n_gaps} gap(s), {n_miss}/{length} px missing near "
                        f"{x_px * 25.4 / DPI:.0f} mm, {y_px * 25.4 / DPI:.0f} mm)"
                    )
        return None

    for src_c, dst_c in ((core_a, cov_b), (core_b, cov_a)):
        for transposed in (False, True):
            err = _scan_axis(src_c, dst_c, transposed)
            if err is not None:
                return err
    return None


def _check_alpha_conservation(a: np.ndarray, b: np.ndarray, page: int) -> str | None:
    """On RGBA pages with transparent background (where most pixels are transparent),
    verify integrated alpha conservation so reducing foreground opacity (e.g. 0.67 * alpha)
    at unchanged support fails cleanly without falsely penalizing stroke width rounding."""
    if a.ndim != 3 or b.ndim != 3 or a.shape[-1] != 4 or b.shape[-1] != 4:
        return None
    h, w = min(a.shape[0], b.shape[0]), min(a.shape[1], b.shape[1])
    al_a = a[:h, :w, 3].astype(np.float64)
    al_b = b[:h, :w, 3].astype(np.float64)
    # Only applies to transparent-canvas pages (not opaque-background pages where alpha==255 everywhere)
    if (
        float((al_a >= 255 - COLOR_TOL).mean()) >= 0.5
        and float((al_b >= 255 - COLOR_TOL).mean()) >= 0.5
    ):
        return None
    sum_a = float(al_a.sum())
    sum_b = float(al_b.sum())
    if max(sum_a, sum_b) < MIN_INK_MASS:
        return None
    ratio = sum_b / max(sum_a, 1.0)
    if INK_MASS_MIN <= ratio <= INK_MASS_MAX:
        return None
    vis_a = al_a > CORE_INK_CAND
    vis_b = al_b > CORE_INK_CAND
    if not vis_a.any() or not vis_b.any():
        return None
    mean_a = float(al_a[vis_a].mean())
    mean_b = float(al_b[vis_b].mean())
    mean_ratio = mean_b / max(mean_a, 1.0)
    if abs(mean_b - mean_a) > COLOR_TOL and not (
        INK_MASS_MIN <= mean_ratio <= INK_MASS_MAX
    ):
        return (
            f"page {page}: integrated opacity differs "
            f"(alpha mass ratio {ratio:.2f}, mean alpha {mean_b:.0f} vs {mean_a:.0f})"
        )
    return None


def mismatch_map(
    a: np.ndarray,
    b: np.ndarray,
    tile_aa_ok: np.ndarray | None = None,
) -> tuple[np.ndarray, int]:
    """Drawn pixels (not background in either image) with no close match in the other image
    within one pixel, allowing symmetric subpixel antialiasing redistribution that preserves
    the local 5x5 integrated RGB ink vector or consistent-shift 12x12 smoothed glyph shape,
    and the number of drawn pixels."""
    bg_a = _background(a)
    bg_b = _background(b)
    diff_a = _diff(a, bg_a)
    diff_b = _diff(b, bg_b)
    drawn = (diff_a > INK) | (diff_b > INK)
    direct_bad = ((_nearest(a, b) > INK) | (_nearest(b, a) > INK)) & drawn
    if not direct_bad.any():
        return direct_bad, int(drawn.sum())
    sa = _sum5x5(bg_a.astype(np.int32) - a.astype(np.int32))
    sb = _sum5x5(bg_b.astype(np.int32) - b.astype(np.int32))
    mag = np.maximum(np.abs(sa).max(axis=-1), np.abs(sb).max(axis=-1))
    tol = np.maximum(5 * INK, (mag * AA_SUM_REL).astype(np.int32))
    both_near = (_max3x3(diff_a) > CORE_INK_CAND) & (_max3x3(diff_b) > CORE_INK_CAND)
    aa_ok = (_env3x3_err(sa, sb) <= tol) & (_env3x3_err(sb, sa) <= tol) & both_near
    if tile_aa_ok is None:
        _, tile_aa_ok = _tile_shape_analysis(a, b, bg_a, bg_b)
    aa_ok |= tile_aa_ok
    return direct_bad & ~aa_ok, int(drawn.sum())


def _max3x3(d: np.ndarray) -> np.ndarray:
    """Separable 3x3 maximum filter over a 2D contrast array."""
    h, w = d.shape
    p = np.pad(d, ((1, 1), (1, 1)), mode="edge")
    v = np.maximum(p[0:h, :], np.maximum(p[1 : h + 1, :], p[2 : h + 2, :]))
    return np.maximum(v[:, 0:w], np.maximum(v[:, 1 : w + 1], v[:, 2 : w + 2]))


def _dilate3x3(mask: np.ndarray) -> np.ndarray:
    """3x3 binary dilation over a 2D boolean mask."""
    h, w = mask.shape
    p = np.pad(mask, ((1, 1), (1, 1)), mode="constant", constant_values=False)
    v = p[0:h, :] | p[1 : h + 1, :] | p[2 : h + 2, :]
    return v[:, 0:w] | v[:, 1 : w + 1] | v[:, 2 : w + 2]


def _neighbors8(mask: np.ndarray) -> np.ndarray:
    """Count of 8-connected True neighbours for each pixel in a 2D boolean mask."""
    m = mask.astype(np.uint8)
    h, w = m.shape
    p = np.pad(m, ((1, 1), (1, 1)), mode="constant", constant_values=0)
    return (
        p[0:h, 0:w]
        + p[0:h, 1 : w + 1]
        + p[0:h, 2 : w + 2]
        + p[1 : h + 1, 0:w]
        + p[1 : h + 1, 2 : w + 2]
        + p[2 : h + 2, 0:w]
        + p[2 : h + 2, 1 : w + 1]
        + p[2 : h + 2, 2 : w + 2]
    )


def _bridges3(mask: np.ndarray) -> np.ndarray:
    """Pixels in `mask` sitting between ink on opposite sides of their 3x3 neighbourhood
    (left & right, or top & bottom) — i.e. interior pixels of continuous strokes of span
    >= 3 px (horizontal, vertical, or diagonal), excluding isolated dots, 2 px stubs, and
    2x2 islands."""
    h, w = mask.shape
    p = np.pad(mask, ((1, 1), (1, 1)), mode="constant", constant_values=False)
    left = p[0:h, 0:w] | p[1 : h + 1, 0:w] | p[2 : h + 2, 0:w]
    right = p[0:h, 2 : w + 2] | p[1 : h + 1, 2 : w + 2] | p[2 : h + 2, 2 : w + 2]
    top = p[0:h, 0:w] | p[0:h, 1 : w + 1] | p[0:h, 2 : w + 2]
    bot = p[2 : h + 2, 0:w] | p[2 : h + 2, 1 : w + 1] | p[2 : h + 2, 2 : w + 2]
    return mask & ((left & right) | (top & bot))


def compare_images(a: np.ndarray, b: np.ndarray, page: int = 1) -> str | None:
    """Compare two rasterised page arrays for both geometry (within 1 px and INK on edges)
    and same-coordinate colour fidelity (within COLOR_TOL on stable interiors and backgrounds).
    When either image carries an alpha channel (4 channels, e.g. SVG with transparency),
    both white and contrasting dark composites are compared so background transparency
    differences (such as `--no-background-color`) are never erased."""
    if abs(a.shape[0] - b.shape[0]) > 1 or abs(a.shape[1] - b.shape[1]) > 1:
        return f"page {page}: size {a.shape[1]}x{a.shape[0]} px expected, got {b.shape[1]}x{b.shape[0]}"
    if a.shape == b.shape and np.array_equal(a, b):
        return None
    if a.ndim == 3 and b.ndim == 3 and (a.shape[-1] == 4 or b.shape[-1] == 4):
        a_norm = _normalize_outer_bg_border(a)
        b_norm = _normalize_outer_bg_border(b)
        d_alpha = _check_alpha_conservation(a_norm, b_norm, page=page)
        if d_alpha is not None:
            return f"transparency mismatch ({d_alpha})"
        d_white = compare_images(
            composite_rgba(a_norm, _WHITE_BG),
            composite_rgba(b_norm, _WHITE_BG),
            page=page,
        )
        if d_white is not None:
            return d_white
        d_dark = compare_images(
            composite_rgba(a_norm, _DARK_BG),
            composite_rgba(b_norm, _DARK_BG),
            page=page,
        )
        if d_dark is not None:
            return f"transparency mismatch ({d_dark})"
        return None
    h, w = min(a.shape[0], b.shape[0]), min(a.shape[1], b.shape[1])
    # A page size may round to one pixel more or less, but the row or column cut off to
    # align the pages must be blank.
    bg_a = _background(a)
    for img in (a, b):
        edge = np.concatenate([img[h:, :].reshape(-1, 3), img[:, w:].reshape(-1, 3)])
        if len(edge) and (_diff(edge, bg_a) > INK).any():
            return f"page {page}: drawing at the page edge differs"
    a, b = a[:h, :w], b[:h, :w]
    bg_b = _background(b)
    if int(_diff(bg_a, bg_b)) > COLOR_TOL:
        return (
            f"page {page}: background colour differs "
            f"(expected {tuple(int(c) for c in bg_a)}, got {tuple(int(c) for c in bg_b)})"
        )
    diff_a = _diff(a, bg_a)
    diff_b = _diff(b, bg_b)
    vis_a = diff_a > COLOR_TOL
    vis_b = diff_b > COLOR_TOL
    n_vis_a = int(vis_a.sum())
    n_vis_b = int(vis_b.sum())
    if n_vis_a >= MAX_IN_BLOCK and not n_vis_b:
        return f"page {page}: blank page (expected visible drawing)"
    if n_vis_b >= MAX_IN_BLOCK and not n_vis_a:
        return f"page {page}: unexpected drawing on blank page"
    # Core stroke ink excludes faint 1 px anti-aliasing halo fringes around darker strokes.
    # Instead of raw pixel-count ratios (which falsely reject legitimate 2 px -> 1 px
    # stroke thinning across sub-pixel rasteriser boundaries), check spatial coverage
    # within 1 px and along-stroke continuity so 2 px -> 1 px thinning, 1 px shifts, and
    # AA halo variations pass while blanking or fragmenting continuous traces into sparse
    # dots or broken dashes fails cleanly.
    max3_a = _max3x3(diff_a)
    max3_b = _max3x3(diff_b)
    core_a = (diff_a > CORE_INK) & (diff_a * 2 >= max3_a)
    core_b = (diff_b > CORE_INK_CAND) & ((diff_b + COLOR_TOL) * 2 >= max3_b)
    n_core_a = int(core_a.sum())
    if n_core_a >= MIN_INK_CHECK:
        cov_all = int((core_a & _dilate3x3(core_b)).sum())
        if cov_all < n_core_a * MIN_INK_COVERAGE:
            return (
                f"page {page}: too little visible drawing "
                f"({cov_all}/{n_core_a} ink pixels covered)"
            )
        cont_a = core_a & (_neighbors8(core_a) >= 1)
        n_cont_a = int(cont_a.sum())
        if n_cont_a >= MIN_STROKE_CHECK:
            conn1_b = core_b & (_neighbors8(core_b) >= 1)
            cov_cont = int((cont_a & _dilate3x3(conn1_b)).sum())
            if cov_cont < n_cont_a * MIN_INK_COVERAGE:
                return (
                    f"page {page}: too little visible drawing "
                    f"({cov_cont}/{n_cont_a} stroke pixels connected)"
                )
        bridge_a = _bridges3(core_a)
        n_bridge_a = int(bridge_a.sum())
        if n_bridge_a >= MIN_STROKE_CHECK:
            bridge_b = _bridges3(core_b)
            cov_bridge = int((bridge_a & _dilate3x3(bridge_b)).sum())
            if cov_bridge < n_bridge_a * MIN_BRIDGE_COVERAGE:
                return (
                    f"page {page}: too little visible drawing "
                    f"({cov_bridge}/{n_bridge_a} continuous stroke pixels preserved)"
                )
        core_b_strict = (diff_b > CORE_INK) & (diff_b * 2 >= max3_b)
        run_err = _check_stroke_run_continuity(
            core_a, core_b_strict, diff_a, diff_b, page
        )
        if run_err is not None:
            return run_err
        # Page-level ink-mass & core-contrast conservation: rejects global contrast fading
        # (e.g. 0.67 * (a - bg) where both total ink mass AND core stroke contrast drop)
        # while allowing subpixel AA redistribution (which conserves total ink mass ~1.0)
        # and 2 px -> 1 px stroke thinning (which conserves peak core stroke contrast).
        ink_sum_a = float(diff_a[vis_a].sum())
        ink_sum_b = float(diff_b[vis_b].sum())
        if max(ink_sum_a, ink_sum_b) >= MIN_INK_MASS:
            mass_ratio = ink_sum_b / max(ink_sum_a, 1.0)
            if not (INK_MASS_MIN <= mass_ratio <= INK_MASS_MAX) and core_b_strict.any():
                mean_core_a = float(diff_a[core_a].mean())
                mean_core_b = float(diff_b[core_b_strict].mean())
                core_ratio = mean_core_b / max(mean_core_a, 1.0)
                if abs(mean_core_b - mean_core_a) > COLOR_TOL and not (
                    INK_MASS_MIN <= core_ratio <= INK_MASS_MAX
                ):
                    return (
                        f"page {page}: foreground contrast differs "
                        f"(ink mass ratio {mass_ratio:.2f}, core contrast "
                        f"{mean_core_b:.0f} vs {mean_core_a:.0f})"
                    )
        matched_core = (core_a & _dilate3x3(diff_b > CORE_INK_CAND)) | (
            core_b_strict & _dilate3x3(diff_a > CORE_INK_CAND)
        )
        n_matched_core = int(matched_core.sum())
        if n_matched_core >= MIN_INK_CHECK:
            bad_stroke = _stroke_color_bad_mask(
                a, b, bg_a, bg_b, matched_core, max3_a, max3_b
            )
            stroke_share = float(bad_stroke.sum()) / n_matched_core
            if stroke_share > MAX_STROKE_COLOR_MISMATCH:
                return f"page {page}: {stroke_share:.1%} of foreground stroke colours differ"
            worst_stroke = worst_block(bad_stroke)
            if worst_stroke >= MAX_IN_BLOCK * 2:
                y, x = np.unravel_index(np.argmax(bad_stroke), bad_stroke.shape)
                return (
                    f"page {page}: foreground stroke colour differs locally "
                    f"({worst_stroke} pixels in a 2 mm square, first near "
                    f"{x * 25.4 / DPI:.0f} mm, {y * 25.4 / DPI:.0f} mm)"
                )
    bad_color, n_stable = color_mismatch_map(a, b)
    if n_stable:
        color_share = float(bad_color.sum()) / n_stable
        if color_share > MAX_COLOR_MISMATCH:
            return f"page {page}: {color_share:.1%} of page colours differ"
        worst_color = worst_block(bad_color)
        if worst_color >= MAX_IN_BLOCK:
            y, x = np.unravel_index(np.argmax(bad_color), bad_color.shape)
            return (
                f"page {page}: interior colour differs locally ({worst_color} pixels in a "
                f"2 mm square, first near {x * 25.4 / DPI:.0f} mm, {y * 25.4 / DPI:.0f} mm)"
            )
    stable_b = _stable_mask(b)
    n_stable_b = int(stable_b.sum())
    if n_stable_b:
        missing_on_flat = (
            stable_b & (_diff(a, b) > COLOR_TOL) & (_nearest(a, b) > COLOR_TOL)
        )
        flat_share = float(missing_on_flat.sum()) / n_stable_b
        if flat_share > MAX_COLOR_MISMATCH:
            return f"page {page}: {flat_share:.1%} of page artwork is missing"
        worst_flat = worst_block(missing_on_flat)
        if worst_flat >= MAX_IN_BLOCK:
            y, x = np.unravel_index(np.argmax(missing_on_flat), missing_on_flat.shape)
            return (
                f"page {page}: drawing differs locally ({worst_flat} pixels in a "
                f"2 mm square, first near {x * 25.4 / DPI:.0f} mm, {y * 25.4 / DPI:.0f} mm)"
            )
    worst_tile, tile_aa_ok = _tile_shape_analysis(a, b, bg_a, bg_b)
    if worst_tile is not None:
        ty, tx, terr = worst_tile
        return (
            f"page {page}: drawing shape differs locally "
            f"(aligned shape error {terr:.2f}, first near "
            f"{tx * 25.4 / DPI:.0f} mm, {ty * 25.4 / DPI:.0f} mm)"
        )
    bad, n = mismatch_map(a, b, tile_aa_ok=tile_aa_ok)
    share = float(bad.sum()) / n if n else 0.0
    if share > MAX_MISMATCH:
        return f"page {page}: {share:.1%} of the drawing differs"
    worst = worst_block(bad)
    if worst >= MAX_IN_BLOCK:
        y, x = np.unravel_index(np.argmax(bad), bad.shape)
        return f"page {page}: drawing differs locally ({worst} pixels in a 2 mm square, first near {x * 25.4 / DPI:.0f} mm, {y * 25.4 / DPI:.0f} mm)"
    return None


def image_mismatch(a: np.ndarray, b: np.ndarray) -> float:
    """Share of drawn pixels that differ; 1.0 if the sizes differ."""
    if a.shape != b.shape:
        return 1.0
    bad, n = mismatch_map(a, b)
    return float(bad.sum()) / n if n else 0.0


def worst_block(bad: np.ndarray) -> int:
    """Most differing pixels in any BLOCK x BLOCK block (blocks offset by half a block too);
    the partial blocks at the right and bottom edges count, padded with matching pixels."""
    best = 0
    for oy in (0, BLOCK // 2):
        for ox in (0, BLOCK // 2):
            m = bad[oy:, ox:]
            m = np.pad(m, ((0, -m.shape[0] % BLOCK), (0, -m.shape[1] % BLOCK)))
            h, w = m.shape
            if h and w:
                best = max(
                    best,
                    int(
                        m[:h, :w]
                        .reshape(h // BLOCK, BLOCK, w // BLOCK, BLOCK)
                        .sum(axis=(1, 3))
                        .max()
                    ),
                )
    return best


def to_png(page: np.ndarray) -> bytes:
    buf = io.BytesIO()
    mode = "RGBA" if (page.ndim == 3 and page.shape[-1] == 4) else "RGB"
    Image.fromarray(page.clip(0, 255).astype(np.uint8), mode=mode).save(
        buf, "PNG", optimize=True
    )
    return buf.getvalue()


def load_png(data: bytes) -> np.ndarray:
    im = Image.open(io.BytesIO(data))
    if im.mode not in ("RGB", "RGBA"):
        raise ValueError(f"recorded page is {im.mode}, not RGB or RGBA")
    return np.asarray(im, dtype=np.int16)


def compare_pages(e: list[np.ndarray], got: str, kind: str) -> str | None:
    """None if the plot file `got` renders to the expected pages `e`, else the first difference."""
    preserve_alpha = kind == "svg" and any(a.ndim == 3 and a.shape[-1] == 4 for a in e)
    try:
        g = pages(
            got,
            kind,
            max_pages=len(e),
            expected_pages=len(e),
            expected_sizes=[(a.shape[1], a.shape[0]) for a in e],
            preserve_alpha=preserve_alpha,
        )
    except (PageCountMismatch, PageSizeMismatch) as x:
        return str(x)
    except EvaluationError:
        raise
    except Exception as x:  # noqa: BLE001 - a submitted plot that cannot be rendered fails
        return f"plot could not be rendered ({type(x).__name__})"
    if len(e) != len(g):
        return f"{len(e)} pages expected, got {len(g)}"
    for i, (a, b) in enumerate(zip(e, g), 1):
        diff = compare_images(a, b, page=i)
        if diff is not None:
            return diff
    return None
