#!/usr/bin/env python3
"""Deterministic fixture generator for gimp-rebuild verifier image (/data/fixtures).

Generates rich raster, alpha, grayscale, SVG vector, corrupt negative fixtures, and multi-layer
XCF / PSD projects using pure NumPy/Pillow + the frozen reference GIMP 3.0.8 binary.
"""

from __future__ import annotations

import math
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageCms, ImageDraw


def _srgb_icc_bytes() -> bytes:
    """Return a valid deterministic sRGB ICC profile byte payload."""
    return ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()


def make_photo_scene(out: Path, width: int = 512, height: int = 384) -> None:
    """Create a rich multi-frequency RGB test image (gradients, chart patches, edges, texture)."""
    y, x = np.mgrid[0:height, 0:width].astype(np.float64)
    u = x / max(1, width - 1)
    v = y / max(1, height - 1)

    # Smooth sky-to-horizon gradient background
    r = 35.0 + 185.0 * (1.0 - v) ** 1.3 + 30.0 * np.sin(2.0 * math.pi * u)
    g = 70.0 + 140.0 * (1.0 - v) + 25.0 * np.cos(2.0 * math.pi * (u + v))
    b = 110.0 + 125.0 * (1.0 - 0.7 * v) + 15.0 * np.sin(4.0 * math.pi * u)

    # High-frequency diagonal stripes in lower-left quadrant (tests blur, sharpen, scaling)
    mask_stripes = (x >= 24) & (x < 176) & (y >= 220) & (y < 356)
    wave = 0.5 + 0.5 * np.sin(0.45 * (x + 0.6 * y))
    r[mask_stripes] = 40.0 + 190.0 * wave[mask_stripes]
    g[mask_stripes] = 60.0 + 160.0 * (1.0 - wave[mask_stripes])
    b[mask_stripes] = 90.0 + 140.0 * wave[mask_stripes]

    # Radial starburst circle in upper-right quadrant (tests edge detection & distortion)
    cx, cy = 370.0, 120.0
    dx, dy = x - cx, y - cy
    dist = np.hypot(dx, dy)
    ang = np.arctan2(dy, dx)
    mask_circle = dist <= 82.0
    spoke = (np.sin(12.0 * ang) > 0).astype(np.float64)
    ring = np.clip(1.0 - dist / 82.0, 0.0, 1.0)
    r[mask_circle] = 225.0 * spoke[mask_circle] + 30.0 * (1.0 - spoke[mask_circle])
    g[mask_circle] = 180.0 * ring[mask_circle] + 40.0
    b[mask_circle] = 210.0 * (1.0 - spoke[mask_circle]) + 25.0

    rgb = np.stack([r, g, b], axis=2)
    rgb = np.clip(np.rint(rgb), 0, 255).astype(np.uint8)
    img = Image.fromarray(rgb, mode="RGB")
    draw = ImageDraw.Draw(img)

    # Macbeth-inspired 12-patch color & grayscale strip in bottom-right
    patches = [
        (115, 82, 68),
        (194, 150, 130),
        (98, 122, 157),
        (87, 108, 67),
        (133, 128, 177),
        (103, 189, 170),
        (214, 126, 44),
        (80, 91, 166),
        (193, 90, 99),
        (94, 60, 108),
        (157, 188, 64),
        (224, 163, 46),
    ]
    px0, py0, pw, ph = 204, 224, 44, 52
    for idx, col in enumerate(patches):
        row, c = divmod(idx, 6)
        x0 = px0 + c * (pw + 4)
        y0 = py0 + row * (ph + 4)
        draw.rectangle(
            [x0, y0, x0 + pw, y0 + ph], fill=col, outline=(20, 20, 20), width=2
        )

    # Crisp geometric frame and diagonal triangle in upper-left
    draw.rectangle(
        [28, 28, 210, 188], fill=(242, 236, 220), outline=(30, 45, 70), width=4
    )
    draw.polygon(
        [(46, 170), (118, 46), (192, 170)], fill=(215, 58, 48), outline=(18, 18, 18)
    )
    draw.ellipse(
        [86, 98, 150, 162], fill=(42, 140, 205), outline=(255, 255, 255), width=3
    )

    img.save(out, format="PNG", dpi=(150, 150), icc_profile=_srgb_icc_bytes())


def make_alpha_badge(out: Path, width: int = 320, height: int = 240) -> None:
    """Create an RGBA image with smooth radial transparency, crisp opaque shapes, and clear border."""
    y, x = np.mgrid[0:height, 0:width].astype(np.float64)
    cx, cy = width / 2.0, height / 2.0
    dist = np.hypot(x - cx, y - cy)

    rgba = np.zeros((height, width, 4), dtype=np.float64)
    # Soft glowing outer halo
    halo = np.clip(1.0 - np.abs(dist - 82.0) / 28.0, 0.0, 1.0)
    rgba[:, :, 0] = 245.0
    rgba[:, :, 1] = 170.0
    rgba[:, :, 2] = 35.0
    rgba[:, :, 3] = 200.0 * halo

    # Solid teal inner disc
    inner = dist <= 60.0
    rgba[inner, 0] = 28.0
    rgba[inner, 1] = 165.0
    rgba[inner, 2] = 152.0
    rgba[inner, 3] = 255.0

    # Semi-transparent magenta overlapping square
    sq = (x >= 150) & (x <= 265) & (y >= 60) & (y <= 175)
    rgba[sq, 0] = 210.0
    rgba[sq, 1] = 48.0
    rgba[sq, 2] = 148.0
    rgba[sq, 3] = 175.0

    img = Image.fromarray(np.clip(np.rint(rgba), 0, 255).astype(np.uint8), mode="RGBA")
    img.save(out, format="PNG", dpi=(96, 96), icc_profile=_srgb_icc_bytes())


def make_gray_pattern(out: Path, width: int = 256, height: int = 256) -> None:
    """Create an 8-bit grayscale zone plate + step wedge."""
    y, x = np.mgrid[0:height, 0:width].astype(np.float64)
    cx, cy = 128.0, 100.0
    r2 = (x - cx) ** 2 + (y - cy) ** 2
    val = 127.5 + 110.0 * np.cos(0.012 * r2)
    # 8-step grayscale wedge across bottom 56 rows
    for step in range(8):
        x0, x1 = step * 32, (step + 1) * 32
        val[200:256, x0:x1] = round(step * 255.0 / 7.0)
    img = Image.fromarray(np.clip(np.rint(val), 0, 255).astype(np.uint8), mode="L")
    img.save(out, format="PNG")


def make_svg_logo(out: Path) -> None:
    """Create a deterministic SVG graphic referencing pinned DejaVu Sans."""
    svg = """<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="320" height="240" viewBox="0 0 320 240">
  <defs>
    <linearGradient id="bg" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#1e3c72"/>
      <stop offset="100%" stop-color="#2a5298"/>
    </linearGradient>
  </defs>
  <rect x="0" y="0" width="320" height="240" fill="url(#bg)"/>
  <circle cx="96" cy="112" r="54" fill="#f39c12" stroke="#ffffff" stroke-width="5"/>
  <polygon points="180,58 278,58 229,164" fill="#2ecc71" stroke="#ecf0f1" stroke-width="4"/>
  <rect x="28" y="182" width="264" height="36" rx="8" fill="#ffffff" fill-opacity="0.9"/>
  <text x="160" y="207" font-family="DejaVu Sans" font-size="20" font-weight="bold"
        fill="#1e3c72" text-anchor="middle">VECTOR TEST</text>
</svg>
"""
    out.write_text(svg, encoding="utf-8")


def make_negative_fixtures(out_dir: Path) -> None:
    """Create intentionally malformed/corrupt/empty files for error-handling checks."""
    (out_dir / "empty.png").write_bytes(b"")
    (out_dir / "corrupt.png").write_bytes(b"\x89PNG\r\n\x1a\nCORRUPTED_HEADER_DATA")
    (out_dir / "corrupt.xcf").write_bytes(b"gimp xcf v011\x00\x00\x00\x01\x00TRUNCATED")
    (out_dir / "truncated.jpg").write_bytes(
        b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00"
    )


def run_gold_script(gold_console: Path, script: str, cwd: Path) -> None:
    """Execute a GIMP 3.0 Script-Fu batch snippet via the frozen gold console binary."""
    with tempfile.TemporaryDirectory() as td:
        env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": td,
            "TMPDIR": td,
            "XDG_CONFIG_HOME": f"{td}/.config",
            "XDG_CACHE_HOME": f"{td}/.cache",
            "XDG_DATA_HOME": f"{td}/.local/share",
            "LC_ALL": "C.UTF-8",
            "LANG": "C.UTF-8",
            "GEGL_USE_OPENCL": "no",
            "OMP_NUM_THREADS": "1",
            "GEGL_THREADS": "1",
        }
        p = subprocess.run(
            [
                str(gold_console),
                "-i",
                "--batch-interpreter=plug-in-script-fu-eval",
                "-b",
                script,
                "--quit",
            ],
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        if p.returncode != 0:
            raise RuntimeError(
                f"gold fixture build failed (rc={p.returncode}):\n{p.stdout}\n{p.stderr}"
            )


def make_layered_projects(gold_console: Path, out_dir: Path) -> None:
    """Build multi-layer XCF and PSD source fixtures via gold GIMP 3.0.8."""
    # NOTE: Script-Fu v3 procedure names verified against GIMP 3.0.8!
    script = f"""
(let* ((img (car (gimp-image-new 400 300 RGB)))
       (bg (car (gimp-layer-new img "Background" 400 300 RGB-IMAGE 100.0 LAYER-MODE-NORMAL)))
       (accent (car (gimp-layer-new img "AccentMultiply" 220 180 RGBA-IMAGE 75.0 LAYER-MODE-MULTIPLY)))
       (glow (car (gimp-layer-new img "MaskedGlow" 400 300 RGBA-IMAGE 85.0 LAYER-MODE-SCREEN)))
       (grp (car (gimp-group-layer-new img "Annotations")))
       (badge (car (gimp-layer-new img "BadgeItem" 120 120 RGBA-IMAGE 90.0 LAYER-MODE-NORMAL))))
  (gimp-image-set-resolution img 150.0 150.0)
  (gimp-image-insert-layer img bg 0 0)
  (gimp-context-set-foreground '(235 230 218))
  (gimp-drawable-fill bg FILL-FOREGROUND)

  (gimp-image-insert-layer img accent 0 0)
  (gimp-layer-set-offsets accent 60 50)
  (gimp-context-set-foreground '(210 75 55))
  (gimp-drawable-fill accent FILL-FOREGROUND)

  (gimp-image-insert-layer img glow 0 0)
  (gimp-context-set-foreground '(50 165 235))
  (gimp-drawable-fill glow FILL-FOREGROUND)
  (let ((mask (car (gimp-layer-create-mask glow ADD-MASK-WHITE))))
    (gimp-layer-add-mask glow mask)
    (gimp-image-select-rectangle img CHANNEL-OP-REPLACE 0 0 200 300)
    (gimp-context-set-foreground '(0 0 0))
    (gimp-drawable-edit-fill mask FILL-FOREGROUND)
    (gimp-selection-none img))

  (gimp-image-insert-layer img grp 0 0)
  (gimp-image-insert-layer img badge grp 0)
  (gimp-layer-set-offsets badge 240 130)
  (gimp-context-set-foreground '(46 184 92))
  (gimp-drawable-fill badge FILL-FOREGROUND)

  (gimp-image-add-hguide img 150)
  (gimp-image-add-vguide img 200)

  (gimp-xcf-save 0 img "{(out_dir / "layered_src.xcf").as_posix()}")
  (file-psd-export #:run-mode RUN-NONINTERACTIVE #:image img #:file "{(out_dir / "multi_layer.psd").as_posix()}")
  (gimp-image-delete img))
"""
    run_gold_script(gold_console, script, out_dir)


def make_wide_gamut_and_import_fixtures(gold_console: Path, out_dir: Path) -> None:
    """Create independent source fixtures for non-sRGB ICC conversion, 7 raster imports, and PDF import."""
    a98_src = Path("/usr/share/color/icc/ghostscript/a98.icc")
    srgb_src = Path("/usr/share/color/icc/ghostscript/srgb.icc")
    if a98_src.is_file() and srgb_src.is_file():
        a98_bytes = a98_src.read_bytes()
        shutil.copy2(srgb_src, out_dir / "srgb.icc")
    else:
        a98_bytes = _srgb_icc_bytes()
        (out_dir / "srgb.icc").write_bytes(a98_bytes)

    with Image.open(out_dir / "photo_scene.png") as im0:
        im0.save(
            out_dir / "wide_gamut.png",
            format="PNG",
            dpi=(150, 150),
            icc_profile=a98_bytes,
        )

    script = f"""
(begin
  (let* ((img (car (gimp-file-load RUN-NONINTERACTIVE "{(out_dir / "photo_scene.png").as_posix()}"))))
    (file-jpeg-export #:run-mode RUN-NONINTERACTIVE #:image img #:file "{(out_dir / "src_photo.jpg").as_posix()}" #:quality 0.88 #:include-color-profile TRUE)
    (gimp-image-scale img 192 144)
    (gimp-file-save RUN-NONINTERACTIVE img "{(out_dir / "src_sample.bmp").as_posix()}")
    (gimp-file-save RUN-NONINTERACTIVE img "{(out_dir / "src_sample.ppm").as_posix()}")
    (gimp-file-save RUN-NONINTERACTIVE img "{(out_dir / "src_sample.tga").as_posix()}")
    (gimp-image-convert-indexed img CONVERT-DITHER-NONE CONVERT-PALETTE-GENERATE 128 FALSE FALSE "")
    (gimp-file-save RUN-NONINTERACTIVE img "{(out_dir / "src_sample.gif").as_posix()}")
    (gimp-image-delete img))
  (let* ((bimg (car (gimp-file-load RUN-NONINTERACTIVE "{(out_dir / "alpha_badge.png").as_posix()}"))))
    (file-tiff-export #:run-mode RUN-NONINTERACTIVE #:image bimg #:file "{(out_dir / "src_badge.tif").as_posix()}" #:compression "lzw" #:include-color-profile TRUE)
    (file-webp-export #:run-mode RUN-NONINTERACTIVE #:image bimg #:file "{(out_dir / "src_badge.webp").as_posix()}" #:lossless TRUE)
    (gimp-image-delete bimg))
  (let* ((svg (car (file-svg-load RUN-NONINTERACTIVE "{(out_dir / "vector_logo.svg").as_posix()}" 96.0 320 240 0))))
    (gimp-file-save RUN-NONINTERACTIVE svg "{(out_dir / "src_doc.pdf").as_posix()}")
    (gimp-image-delete svg)))
"""
    run_gold_script(gold_console, script, out_dir)


def main() -> None:
    if len(sys.argv) != 3:
        sys.exit("usage: fixtures_gen.py GOLD_GIMP_CONSOLE OUT_DIR")
    gold_console = Path(sys.argv[1])
    out_dir = Path(sys.argv[2])
    out_dir.mkdir(parents=True, exist_ok=True)
    make_photo_scene(out_dir / "photo_scene.png")
    make_alpha_badge(out_dir / "alpha_badge.png")
    make_gray_pattern(out_dir / "gray_pattern.png")
    make_svg_logo(out_dir / "vector_logo.svg")
    make_negative_fixtures(out_dir)
    make_layered_projects(gold_console, out_dir)
    make_wide_gamut_and_import_fixtures(gold_console, out_dir)
    print("generated fixtures:", sorted(p.name for p in out_dir.iterdir()))


if __name__ == "__main__":
    main()
