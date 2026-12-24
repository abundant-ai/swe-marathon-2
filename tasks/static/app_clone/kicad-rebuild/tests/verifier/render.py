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


def mismatch_map(a: np.ndarray, b: np.ndarray) -> tuple[np.ndarray, int]:
    """Drawn pixels (not background in either image) with no close match in the other image
    within one pixel, allowing symmetric subpixel antialiasing redistribution that preserves
    the local 5x5 integrated RGB ink vector, and the number of drawn pixels."""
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
    aa_ok = (
        (_env3x3_err(sa, sb) <= tol)
        & (_env3x3_err(sb, sa) <= tol)
        & (_max3x3(diff_a) > CORE_INK_CAND)
        & (_max3x3(diff_b) > CORE_INK_CAND)
    )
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
    if a.ndim == 3 and b.ndim == 3 and (a.shape[-1] == 4 or b.shape[-1] == 4):
        a_norm = _normalize_outer_bg_border(a)
        b_norm = _normalize_outer_bg_border(b)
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
    bad, n = mismatch_map(a, b)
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
