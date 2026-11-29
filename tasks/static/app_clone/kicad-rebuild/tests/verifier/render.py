"""Rasterises plot outputs (SVG, PDF, PostScript) and compares the images, so that a plot matches
when it draws the same picture, whatever the order and grouping of its drawing commands."""

from __future__ import annotations

import io
import os
import subprocess
import tempfile

import numpy as np
from PIL import Image

DPI = 100
INK = (
    64  # levels (0-255) any colour channel of two pixels may differ by and still match
)
MAX_MISMATCH = 0.01  # share of the drawn pixels allowed to differ
BLOCK = 8  # pixels (2 mm at 100 dpi): a block this size with ...
MAX_IN_BLOCK = (
    6  # ... this many differing pixels is a local difference (a missing or wrong label)
)


def pages(path: str, kind: str) -> list[np.ndarray]:
    """RGB images (height x width x 3) of the pages of an SVG, PDF or PS file; raises on
    unreadable input."""
    with tempfile.TemporaryDirectory() as d:
        if kind == "svg":
            out = os.path.join(d, "p-1.png")
            subprocess.run(
                [
                    "rsvg-convert",
                    "--dpi-x",
                    str(DPI),
                    "--dpi-y",
                    str(DPI),
                    "-b",
                    "white",
                    "-o",
                    out,
                    path,
                ],
                check=True,
                capture_output=True,
                timeout=120,
            )
        elif kind == "pdf":
            subprocess.run(
                ["pdftoppm", "-r", str(DPI), "-png", path, os.path.join(d, "p")],
                check=True,
                capture_output=True,
                timeout=120,
            )
        elif kind == "ps":
            subprocess.run(
                [
                    "gs",
                    "-q",
                    "-dSAFER",
                    "-dBATCH",
                    "-dNOPAUSE",
                    "-sDEVICE=png16m",
                    f"-r{DPI}",
                    f"-sOutputFile={d}/p-%d.png",
                    path,
                ],
                check=True,
                capture_output=True,
                timeout=120,
            )
        else:
            raise ValueError(kind)
        files = sorted(
            (f for f in os.listdir(d) if f.endswith(".png")),
            key=lambda f: int(f.rsplit("-", 1)[1].split(".")[0]),
        )
        return [_rgb(Image.open(os.path.join(d, f))) for f in files]


def _rgb(im: Image.Image) -> np.ndarray:
    """RGB pixels, transparency composited on white (as rsvg-convert -b white does)."""
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        bg = Image.new("RGBA", im.size, (255, 255, 255, 255))
        im = Image.alpha_composite(bg, im)
    return np.asarray(im.convert("RGB"), dtype=np.int16)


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


def mismatch_map(a: np.ndarray, b: np.ndarray) -> tuple[np.ndarray, int]:
    """Drawn pixels (not background in either image) with no close match in the other image
    within one pixel, and the number of drawn pixels."""
    c = a.clip(0, 255).astype(np.int64)
    key = (c[..., 0] << 16 | c[..., 1] << 8 | c[..., 2]).ravel()
    k = int(np.bincount(key).argmax())
    bg = np.array([k >> 16 & 255, k >> 8 & 255, k & 255], dtype=np.int16)
    drawn = (_diff(a, bg) > INK) | (_diff(b, bg) > INK)
    bad = ((_nearest(a, b) > INK) | (_nearest(b, a) > INK)) & drawn
    return bad, int(drawn.sum())


def image_mismatch(a: np.ndarray, b: np.ndarray) -> float:
    """Share of drawn pixels that differ; 1.0 if the sizes differ."""
    if a.shape != b.shape:
        return 1.0
    bad, n = mismatch_map(a, b)
    return float(bad.sum()) / n if n else 0.0


def worst_block(bad: np.ndarray) -> int:
    """Most differing pixels in any BLOCK x BLOCK block (blocks offset by half a block too)."""
    best = 0
    for oy in (0, BLOCK // 2):
        for ox in (0, BLOCK // 2):
            m = bad[oy:, ox:]
            h, w = m.shape[0] // BLOCK * BLOCK, m.shape[1] // BLOCK * BLOCK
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
    Image.fromarray(page.clip(0, 255).astype(np.uint8), mode="RGB").save(
        buf, "PNG", optimize=True
    )
    return buf.getvalue()


def load_png(data: bytes) -> np.ndarray:
    im = Image.open(io.BytesIO(data))
    if im.mode != "RGB":
        raise ValueError(f"recorded page is {im.mode}, not RGB")
    return np.asarray(im, dtype=np.int16)


def compare_pages(e: list[np.ndarray], got: str, kind: str) -> str | None:
    """None if the plot file `got` renders to the expected pages `e`, else the first difference."""
    try:
        g = pages(got, kind)
    except Exception as x:  # noqa: BLE001 - a submitted plot that cannot be rendered fails
        return f"plot could not be rendered ({type(x).__name__})"
    if len(e) != len(g):
        return f"{len(e)} pages expected, got {len(g)}"
    for i, (a, b) in enumerate(zip(e, g), 1):
        if abs(a.shape[0] - b.shape[0]) > 1 or abs(a.shape[1] - b.shape[1]) > 1:
            return f"page {i}: size {a.shape[1]}x{a.shape[0]} px expected, got {b.shape[1]}x{b.shape[0]}"
        h, w = min(a.shape[0], b.shape[0]), min(a.shape[1], b.shape[1])
        a, b = a[:h, :w], b[:h, :w]  # a page size may round to one pixel more or less
        bad, n = mismatch_map(a, b)
        share = float(bad.sum()) / n if n else 0.0
        if share > MAX_MISMATCH:
            return f"page {i}: {share:.1%} of the drawing differs"
        worst = worst_block(bad)
        if worst >= MAX_IN_BLOCK:
            y, x = np.unravel_index(np.argmax(bad), bad.shape)
            return f"page {i}: drawing differs locally ({worst} pixels in a 2 mm square, first near {x * 25.4 / DPI:.0f} mm, {y * 25.4 / DPI:.0f} mm)"
    return None
