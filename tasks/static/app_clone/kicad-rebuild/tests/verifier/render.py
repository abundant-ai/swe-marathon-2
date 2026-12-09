"""Rasterises plot outputs (SVG, PDF, PostScript) and compares the images, so that a plot matches
when it draws the same picture, whatever the order and grouping of its drawing commands."""

from __future__ import annotations

import io
import os
import shutil
import subprocess
import tempfile

import numpy as np
from PIL import Image

from .contracts import EvaluationError

DPI = 100
INK = (
    64  # levels (0-255) any colour channel of two pixels may differ by and still match
)
MAX_MISMATCH = 0.01  # share of the drawn pixels allowed to differ
BLOCK = 8  # pixels (2 mm at 100 dpi): a block this size with ...
MAX_IN_BLOCK = (
    6  # ... this many differing pixels is a local difference (a missing or wrong label)
)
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


def pages(path: str, kind: str) -> list[np.ndarray]:
    """RGB images (height x width x 3) of the pages of an SVG, PDF or PS file; raises on
    unreadable input, EvaluationError if a renderer cannot be started."""
    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, "in." + kind)
        shutil.copyfile(path, src)
        if os.geteuid() == 0:
            for x in (d, src):
                os.chown(x, RENDER_UID, RENDER_UID)
        path = src
        if kind == "svg":
            out = os.path.join(d, "p-1.png")
            _run(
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
                ]
            )
        elif kind == "pdf":
            _run(["pdftoppm", "-r", str(DPI), "-png", path, os.path.join(d, "p")])
        elif kind == "ps":
            _run(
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
                ]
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


def _background(a: np.ndarray) -> np.ndarray:
    """The most common colour of an image."""
    c = a.clip(0, 255).astype(np.int64)
    key = (c[..., 0] << 16 | c[..., 1] << 8 | c[..., 2]).ravel()
    k = int(np.bincount(key).argmax())
    return np.array([k >> 16 & 255, k >> 8 & 255, k & 255], dtype=np.int16)


def mismatch_map(a: np.ndarray, b: np.ndarray) -> tuple[np.ndarray, int]:
    """Drawn pixels (not background in either image) with no close match in the other image
    within one pixel, and the number of drawn pixels."""
    bg = _background(a)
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
    except EvaluationError:
        raise
    except Exception as x:  # noqa: BLE001 - a submitted plot that cannot be rendered fails
        return f"plot could not be rendered ({type(x).__name__})"
    if len(e) != len(g):
        return f"{len(e)} pages expected, got {len(g)}"
    for i, (a, b) in enumerate(zip(e, g), 1):
        if abs(a.shape[0] - b.shape[0]) > 1 or abs(a.shape[1] - b.shape[1]) > 1:
            return f"page {i}: size {a.shape[1]}x{a.shape[0]} px expected, got {b.shape[1]}x{b.shape[0]}"
        h, w = min(a.shape[0], b.shape[0]), min(a.shape[1], b.shape[1])
        # A page size may round to one pixel more or less, but the row or column cut off to
        # align the pages must be blank.
        for img in (a, b):
            edge = np.concatenate(
                [img[h:, :].reshape(-1, 3), img[:, w:].reshape(-1, 3)]
            )
            if len(edge) and (_diff(edge, _background(a)) > INK).any():
                return f"page {i}: drawing at the page edge differs"
        a, b = a[:h, :w], b[:h, :w]
        bad, n = mismatch_map(a, b)
        share = float(bad.sum()) / n if n else 0.0
        if share > MAX_MISMATCH:
            return f"page {i}: {share:.1%} of the drawing differs"
        worst = worst_block(bad)
        if worst >= MAX_IN_BLOCK:
            y, x = np.unravel_index(np.argmax(bad), bad.shape)
            return f"page {i}: drawing differs locally ({worst} pixels in a 2 mm square, first near {x * 25.4 / DPI:.0f} mm, {y * 25.4 / DPI:.0f} mm)"
    return None
