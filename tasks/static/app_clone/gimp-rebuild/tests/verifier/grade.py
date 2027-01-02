"""Live-gold deterministic grading engine across 12 GIMP capability families.

Runs each test case against the frozen reference GIMP 3.0.8 (`/opt/gimp-gold`) and the
submitted binaries (`/app/rebuild/bin/gimp-console`, `/app/rebuild/bin/gimp`) in parallel across
isolated worker UIDs (`10100..10115`), enforcing network containment, 120s per-run wall timeout,
2 GiB physical RSS monitoring (never RLIMIT_AS), bounded stdout/stderr capture, and leftover
process detection.
"""

from __future__ import annotations

import errno
import json
import os
import re
import selectors
import shutil
import signal
import stat
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .compare import (
    compare_images,
    compare_json_reports,
    compare_pdfs,
    compare_psd_structure,
    compare_xcf_structure,
)
from .contracts import EvaluationError, VerificationContext
from .harness import (
    NETNS,
    SYSTEM_PYTHON,
    chown_tree,
    clean_user_temp,
    detect_leftover_user_procs,
    kill_user,
    live_user_pids_and_rss,
    netns_works,
    nonet_works,
    stage_nonet,
)

MAX_STREAM_BYTES = 16 << 20  # 16 MiB cap per stdout/stderr stream
RSS_POLL_INTERVAL = 0.05  # 50 ms physical RSS + pipe select interval

CANDIDATE_EXEC_ERRNOS = frozenset(
    {
        errno.ENOEXEC,
        errno.ENOENT,
        errno.EACCES,
        errno.EISDIR,
        errno.ENOTDIR,
        errno.ELOOP,
        errno.ENAMETOOLONG,
        errno.ETXTBSY,
    }
)

EXPECTED_FAMILIES = frozenset(
    {
        "cli_core",
        "xcf_layers",
        "blend_modes",
        "masks_channels",
        "selections_transforms",
        "color_adjustments",
        "filters_blur_sharpen",
        "filters_edge_distort",
        "text_drawing",
        "io_formats",
        "metadata_roundtrip",
        "negative_robustness",
    }
)


@dataclass(frozen=True)
class OutputCheck:
    """One output artifact or stream assertion for a deterministic case."""

    filename: str  # relative output filename (or "" for stdout)
    kind: str  # "image", "xcf", "psd", "json_stdout", "cli_contains", "file_absent"
    preset: str = "strict"
    expected_substrings: tuple[str, ...] = ()
    expected_tiff_compression: int | None = None


@dataclass(frozen=True)
class CaseSpec:
    """Definition of one live-gold deterministic test case."""

    case_id: str
    family: str
    binary: str  # "gimp-console" or "gimp"
    argv: tuple[str, ...]
    outputs: tuple[OutputCheck, ...] = ()
    expect_exit: str = "zero"  # "zero" or "nonzero"
    input_files: tuple[str, ...] = ()
    extra_check: str = ""  # optional secondary verification tag
    stdin_text: str | None = None
    notes: str = ""


@dataclass
class RunResult:
    rc: int | None
    stdout: bytes
    stderr: bytes
    timed_out: bool = False
    rss_exceeded: bool = False
    peak_rss_bytes: int = 0
    leftover_procs: bool = False
    exec_error: str | None = None
    seconds: float = 0.0
    out_dir: Path | None = None
    _cleanup_dir: Path | None = field(default=None, repr=False)

    def close(self) -> None:
        if self._cleanup_dir is not None:
            shutil.rmtree(self._cleanup_dir, ignore_errors=True)
            self._cleanup_dir = None


def _sf_args(script: str) -> tuple[str, ...]:
    """Standard GIMP 3.0 headless Script-Fu batch arguments."""
    return ("-i", "--batch-interpreter=plug-in-script-fu-eval", "-b", script, "--quit")


def build_cases() -> tuple[CaseSpec, ...]:
    """Construct the complete 12-family deterministic test suite."""
    cases: list[CaseSpec] = []

    # ------------------------------------------------------------------ 1. cli_core
    cases.append(
        CaseSpec(
            case_id="cli_version_gimp",
            family="cli_core",
            binary="gimp",
            argv=("--version",),
            outputs=(OutputCheck("", "cli_version"),),
        )
    )
    cases.append(
        CaseSpec(
            case_id="cli_version_console",
            family="cli_core",
            binary="gimp-console",
            argv=("--version",),
            outputs=(OutputCheck("", "cli_version"),),
        )
    )
    cases.append(
        CaseSpec(
            case_id="cli_help",
            family="cli_core",
            binary="gimp",
            argv=("--help",),
            outputs=(OutputCheck("", "cli_help"),),
        )
    )
    cases.append(
        CaseSpec(
            case_id="cli_headless_gimp_no_display",
            family="cli_core",
            binary="gimp",
            argv=_sf_args(
                "(let* ((img (car (gimp-image-new 64 48 RGB))) "
                '(lyr (car (gimp-layer-new img "BG" 64 48 RGB-IMAGE 100.0 LAYER-MODE-NORMAL)))) '
                "(gimp-image-insert-layer img lyr 0 0) "
                "(gimp-context-set-foreground '(40 120 200)) "
                "(gimp-drawable-fill lyr FILL-FOREGROUND) "
                '(gimp-file-save RUN-NONINTERACTIVE img "{OUT}/headless.png") '
                "(gimp-image-delete img))"
            ),
            outputs=(OutputCheck("headless.png", "image", "strict"),),
        )
    )
    cases.append(
        CaseSpec(
            case_id="cli_multi_batch_flags",
            family="cli_core",
            binary="gimp-console",
            argv=(
                "-i",
                "--batch-interpreter=plug-in-script-fu-eval",
                "-b",
                (
                    "(let* ((img (car (gimp-image-new 80 60 RGB))) "
                    '(lyr (car (gimp-layer-new img "B1" 80 60 RGB-IMAGE 100.0 LAYER-MODE-NORMAL)))) '
                    "(gimp-image-insert-layer img lyr 0 0) "
                    "(gimp-context-set-foreground '(220 90 40)) "
                    "(gimp-drawable-fill lyr FILL-FOREGROUND) "
                    '(gimp-file-save RUN-NONINTERACTIVE img "{OUT}/part1.png") '
                    "(gimp-image-delete img))"
                ),
                "-b",
                (
                    '(let* ((img (car (gimp-file-load RUN-NONINTERACTIVE "{OUT}/part1.png")))) '
                    "(gimp-image-flip img ORIENTATION-HORIZONTAL) "
                    '(gimp-file-save RUN-NONINTERACTIVE img "{OUT}/part2.png") '
                    "(gimp-image-delete img))"
                ),
                "--quit",
            ),
            outputs=(
                OutputCheck("part1.png", "image", "strict"),
                OutputCheck("part2.png", "image", "strict"),
            ),
        )
    )
    cases.append(
        CaseSpec(
            case_id="cli_stdin_batch",
            family="cli_core",
            binary="gimp-console",
            argv=(
                "-i",
                "--batch-interpreter=plug-in-script-fu-eval",
                "-b",
                "-",
                "--quit",
            ),
            stdin_text=(
                "(let* ((img (car (gimp-image-new 72 54 RGB))) "
                '(lyr (car (gimp-layer-new img "S" 72 54 RGB-IMAGE 100.0 LAYER-MODE-NORMAL)))) '
                "(gimp-image-insert-layer img lyr 0 0) "
                "(gimp-context-set-foreground '(65 175 110)) "
                "(gimp-drawable-fill lyr FILL-FOREGROUND) "
                '(gimp-file-save RUN-NONINTERACTIVE img "{OUT}/stdin_out.png") '
                "(gimp-image-delete img))\n"
            ),
            outputs=(OutputCheck("stdin_out.png", "image", "strict"),),
        )
    )

    # ------------------------------------------------------------------ 2. xcf_layers
    cases.append(
        CaseSpec(
            case_id="xcf_multilayer_create_and_composite",
            family="xcf_layers",
            binary="gimp-console",
            argv=_sf_args(
                "(let* ((img (car (gimp-image-new 300 220 RGB))) "
                '(bg (car (gimp-layer-new img "Base" 300 220 RGB-IMAGE 100.0 LAYER-MODE-NORMAL))) '
                '(mid (car (gimp-layer-new img "MidBox" 160 120 RGBA-IMAGE 65.0 LAYER-MODE-NORMAL))) '
                '(top (car (gimp-layer-new img "TopStrip" 300 60 RGBA-IMAGE 80.0 LAYER-MODE-MULTIPLY))) '
                '(hidden (car (gimp-layer-new img "HiddenNote" 100 100 RGBA-IMAGE 100.0 LAYER-MODE-NORMAL)))) '
                "(gimp-image-insert-layer img bg 0 0) "
                "(gimp-context-set-foreground '(240 232 210)) (gimp-drawable-fill bg FILL-FOREGROUND) "
                "(gimp-image-insert-layer img mid 0 0) (gimp-layer-set-offsets mid 45 35) "
                "(gimp-context-set-foreground '(35 125 215)) (gimp-drawable-fill mid FILL-FOREGROUND) "
                "(gimp-image-insert-layer img top 0 0) (gimp-layer-set-offsets top 0 80) "
                "(gimp-context-set-foreground '(215 65 55)) (gimp-drawable-fill top FILL-FOREGROUND) "
                "(gimp-image-insert-layer img hidden 0 0) "
                "(gimp-context-set-foreground '(0 0 0)) (gimp-drawable-fill hidden FILL-FOREGROUND) "
                "(gimp-item-set-visible hidden FALSE) "
                '(gimp-xcf-save 0 img "{OUT}/stack.xcf") '
                '(gimp-file-save RUN-NONINTERACTIVE img "{OUT}/stack.png") '
                "(gimp-image-delete img))"
            ),
            outputs=(
                OutputCheck("stack.xcf", "xcf"),
                OutputCheck("stack.png", "image", "strict"),
            ),
        )
    )
    cases.append(
        CaseSpec(
            case_id="xcf_load_edit_roundtrip",
            family="xcf_layers",
            binary="gimp-console",
            input_files=("layered_src.xcf",),
            argv=_sf_args(
                '(let* ((img (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/layered_src.xcf"))) '
                "(layers (vector->list (car (gimp-image-get-layers img))))) "
                "(for-each (lambda (l) "
                '  (when (string=? (car (gimp-item-get-name l)) "AccentMultiply") '
                "    (gimp-layer-set-opacity l 45.0) "
                "    (gimp-layer-set-offsets l 90 70))) layers) "
                '(gimp-xcf-save 0 img "{OUT}/edited.xcf") '
                '(gimp-file-save RUN-NONINTERACTIVE img "{OUT}/edited.png") '
                "(gimp-image-delete img))"
            ),
            outputs=(
                OutputCheck("edited.xcf", "xcf"),
                OutputCheck("edited.png", "image", "strict"),
            ),
        )
    )
    cases.append(
        CaseSpec(
            case_id="xcf_groups_merge_flatten",
            family="xcf_layers",
            binary="gimp-console",
            input_files=("layered_src.xcf",),
            argv=_sf_args(
                '(let* ((img (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/layered_src.xcf")))) '
                "(gimp-image-merge-visible-layers img CLIP-TO-IMAGE) "
                '(gimp-xcf-save 0 img "{OUT}/merged.xcf") '
                '(gimp-file-save RUN-NONINTERACTIVE img "{OUT}/merged.png") '
                "(gimp-image-delete img))"
            ),
            outputs=(
                OutputCheck("merged.xcf", "xcf"),
                OutputCheck("merged.png", "image", "strict"),
            ),
        )
    )
    cases.append(
        CaseSpec(
            case_id="xcf_alpha_channel_ops",
            family="xcf_layers",
            binary="gimp-console",
            input_files=("photo_scene.png",),
            argv=_sf_args(
                '(let* ((img (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/photo_scene.png"))) '
                "(lyr (vector-ref (car (gimp-image-get-layers img)) 0))) "
                "(gimp-layer-add-alpha lyr) "
                "(gimp-image-select-ellipse img CHANNEL-OP-REPLACE 80 60 220 180) "
                "(gimp-selection-invert img) "
                "(gimp-drawable-edit-clear lyr) "
                "(gimp-selection-none img) "
                '(gimp-file-save RUN-NONINTERACTIVE img "{OUT}/cutout.png") '
                "(gimp-image-delete img))"
            ),
            outputs=(OutputCheck("cutout.png", "image", "strict"),),
        )
    )

    # ------------------------------------------------------------------ 3. blend_modes
    def _blend_case(cid: str, modes: list[tuple[str, str, float]]) -> CaseSpec:
        # Stacks 256x256 photo_scene + alpha_badge overlay slices in given blend modes
        parts = [
            (
                '(let* ((img (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/photo_scene.png")))) '
                "(gimp-image-scale img 256 192) "
            )
        ]
        for idx, (mconst, mname, opac) in enumerate(modes):
            xoff = (idx % 2) * 128
            yoff = (idx // 2) * 96
            parts.append(
                f'(let* ((ov (car (gimp-file-load-layer RUN-NONINTERACTIVE img "{{IN}}/alpha_badge.png")))) '
                f'(gimp-item-set-name ov "{mname}") '
                f"(gimp-image-insert-layer img ov 0 0) "
                f"(gimp-layer-scale ov 128 96 FALSE) "
                f"(gimp-layer-set-offsets ov {xoff} {yoff}) "
                f"(gimp-layer-set-mode ov {mconst}) "
                f"(gimp-layer-set-opacity ov {opac})) "
            )
        parts.append(
            '(gimp-xcf-save 0 img "{OUT}/blend.xcf") '
            '(gimp-file-save RUN-NONINTERACTIVE img "{OUT}/blend.png") '
            "(gimp-image-delete img))"
        )
        return CaseSpec(
            case_id=cid,
            family="blend_modes",
            binary="gimp-console",
            input_files=("photo_scene.png", "alpha_badge.png"),
            argv=_sf_args("".join(parts)),
            outputs=(
                OutputCheck("blend.xcf", "xcf"),
                OutputCheck("blend.png", "image", "filter"),
            ),
        )

    cases.append(
        _blend_case(
            "blend_core_quad",
            [
                ("LAYER-MODE-MULTIPLY", "Multiply", 100.0),
                ("LAYER-MODE-SCREEN", "Screen", 90.0),
                ("LAYER-MODE-OVERLAY", "Overlay", 85.0),
                ("LAYER-MODE-DIFFERENCE", "Difference", 80.0),
            ],
        )
    )
    cases.append(
        _blend_case(
            "blend_darken_lighten_arith",
            [
                ("LAYER-MODE-DARKEN-ONLY", "Darken", 100.0),
                ("LAYER-MODE-LIGHTEN-ONLY", "Lighten", 100.0),
                ("LAYER-MODE-ADDITION", "Addition", 75.0),
                ("LAYER-MODE-SUBTRACT", "Subtract", 75.0),
            ],
        )
    )
    cases.append(
        _blend_case(
            "blend_dodge_burn_lights",
            [
                ("LAYER-MODE-DODGE", "Dodge", 85.0),
                ("LAYER-MODE-BURN", "Burn", 85.0),
                ("LAYER-MODE-HARDLIGHT", "HardLight", 90.0),
                ("LAYER-MODE-SOFTLIGHT", "SoftLight", 90.0),
            ],
        )
    )
    cases.append(
        _blend_case(
            "blend_grain_divide",
            [
                ("LAYER-MODE-GRAIN-EXTRACT", "GrainExtract", 90.0),
                ("LAYER-MODE-GRAIN-MERGE", "GrainMerge", 90.0),
                ("LAYER-MODE-DIVIDE", "Divide", 70.0),
                ("LAYER-MODE-EXCLUSION", "Exclusion", 85.0),
            ],
        )
    )
    cases.append(
        _blend_case(
            "blend_hsl_hsv_modes",
            [
                ("LAYER-MODE-HSV-HUE", "Hue", 100.0),
                ("LAYER-MODE-HSV-SATURATION", "Saturation", 100.0),
                ("LAYER-MODE-HSL-COLOR", "Color", 100.0),
                ("LAYER-MODE-HSV-VALUE", "Value", 100.0),
            ],
        )
    )

    # ------------------------------------------------------------------ 4. masks_channels
    cases.append(
        CaseSpec(
            case_id="mask_create_paint_composite",
            family="masks_channels",
            binary="gimp-console",
            input_files=("photo_scene.png",),
            argv=_sf_args(
                '(let* ((img (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/photo_scene.png"))) '
                "(bg (vector-ref (car (gimp-image-get-layers img)) 0)) "
                '(ov (car (gimp-layer-new img "RedTint" 512 384 RGBA-IMAGE 100.0 LAYER-MODE-NORMAL)))) '
                "(gimp-image-insert-layer img ov 0 0) "
                "(gimp-context-set-foreground '(230 35 45)) (gimp-drawable-fill ov FILL-FOREGROUND) "
                "(let ((mask (car (gimp-layer-create-mask ov ADD-MASK-BLACK)))) "
                "  (gimp-layer-add-mask ov mask) "
                "  (gimp-image-select-ellipse img CHANNEL-OP-REPLACE 96 64 320 256) "
                "  (gimp-selection-feather img 24.0) "
                "  (gimp-context-set-foreground '(255 255 255)) "
                "  (gimp-drawable-edit-fill mask FILL-FOREGROUND) "
                "  (gimp-selection-none img)) "
                '(gimp-xcf-save 0 img "{OUT}/masked.xcf") '
                '(gimp-file-save RUN-NONINTERACTIVE img "{OUT}/masked.png") '
                "(gimp-image-delete img))"
            ),
            outputs=(
                OutputCheck("masked.xcf", "xcf"),
                OutputCheck("masked.png", "image", "filter"),
            ),
        )
    )
    cases.append(
        CaseSpec(
            case_id="mask_invert_and_apply",
            family="masks_channels",
            binary="gimp-console",
            input_files=("layered_src.xcf",),
            argv=_sf_args(
                '(let* ((img (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/layered_src.xcf"))) '
                "(layers (vector->list (car (gimp-image-get-layers img))))) "
                "(for-each (lambda (l) "
                '  (when (string=? (car (gimp-item-get-name l)) "MaskedGlow") '
                "    (let ((m (car (gimp-layer-get-mask l)))) "
                "      (gimp-drawable-invert m FALSE) "
                "      (gimp-layer-remove-mask l MASK-APPLY)))) layers) "
                '(gimp-xcf-save 0 img "{OUT}/applied.xcf") '
                '(gimp-file-save RUN-NONINTERACTIVE img "{OUT}/applied.png") '
                "(gimp-image-delete img))"
            ),
            outputs=(
                OutputCheck("applied.xcf", "xcf"),
                OutputCheck("applied.png", "image", "strict"),
            ),
        )
    )
    cases.append(
        CaseSpec(
            case_id="mask_from_alpha_and_grayscale",
            family="masks_channels",
            binary="gimp-console",
            input_files=("alpha_badge.png",),
            argv=_sf_args(
                '(let* ((img (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/alpha_badge.png"))) '
                "(lyr (vector-ref (car (gimp-image-get-layers img)) 0)) "
                "(mask (car (gimp-layer-create-mask lyr ADD-MASK-ALPHA-TRANSFER)))) "
                "(gimp-layer-add-mask lyr mask) "
                '(gimp-xcf-save 0 img "{OUT}/alpha_mask.xcf") '
                '(gimp-file-save RUN-NONINTERACTIVE img "{OUT}/alpha_mask.png") '
                "(gimp-image-delete img))"
            ),
            outputs=(
                OutputCheck("alpha_mask.xcf", "xcf"),
                OutputCheck("alpha_mask.png", "image", "strict"),
            ),
        )
    )
    cases.append(
        CaseSpec(
            case_id="custom_channel_to_selection",
            family="masks_channels",
            binary="gimp-console",
            input_files=("photo_scene.png",),
            argv=_sf_args(
                '(let* ((img (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/photo_scene.png"))) '
                '(ch (car (gimp-channel-new img "FocusZone" 512 384 50.0 \'(255 0 0))))) '
                "(gimp-image-insert-channel img ch 0 0) "
                "(gimp-item-set-visible ch FALSE) "
                "(gimp-image-select-rectangle img CHANNEL-OP-REPLACE 60 40 200 160) "
                "(gimp-context-set-foreground '(255 255 255)) "
                "(gimp-drawable-edit-fill ch FILL-FOREGROUND) "
                "(gimp-selection-none img) "
                '(gimp-file-save RUN-NONINTERACTIVE img "{OUT}/chan_saved.xcf") '
                "(gimp-image-delete img) "
                '(let* ((img2 (car (gimp-file-load RUN-NONINTERACTIVE "{OUT}/chan_saved.xcf"))) '
                "       (lyr2 (vector-ref (car (gimp-image-get-layers img2)) 0)) "
                "       (ch2 (vector-ref (car (gimp-image-get-channels img2)) 0))) "
                "  (gimp-image-select-item img2 CHANNEL-OP-REPLACE ch2) "
                "  (gimp-drawable-invert lyr2 FALSE) "
                "  (gimp-selection-none img2) "
                '  (gimp-file-save RUN-NONINTERACTIVE img2 "{OUT}/chan_sel.png") '
                "  (gimp-image-delete img2)))"
            ),
            outputs=(
                OutputCheck("chan_saved.xcf", "xcf", "strict"),
                OutputCheck("chan_sel.png", "image", "strict"),
            ),
        )
    )

    # ------------------------------------------------------------------ 5. selections_transforms
    cases.append(
        CaseSpec(
            case_id="sel_boolean_feather_fill",
            family="selections_transforms",
            binary="gimp-console",
            argv=_sf_args(
                "(let* ((img (car (gimp-image-new 280 200 RGB))) "
                '(lyr (car (gimp-layer-new img "Canvas" 280 200 RGB-IMAGE 100.0 LAYER-MODE-NORMAL)))) '
                "(gimp-image-insert-layer img lyr 0 0) "
                "(gimp-context-set-foreground '(245 245 245)) (gimp-drawable-fill lyr FILL-FOREGROUND) "
                "(gimp-image-select-rectangle img CHANNEL-OP-REPLACE 30 30 140 120) "
                "(gimp-image-select-ellipse img CHANNEL-OP-ADD 120 40 120 120) "
                "(gimp-image-select-rectangle img CHANNEL-OP-SUBTRACT 100 70 60 60) "
                "(gimp-selection-feather img 6.0) "
                "(gimp-context-set-foreground '(38 110 198)) "
                "(gimp-drawable-edit-fill lyr FILL-FOREGROUND) "
                "(gimp-selection-none img) "
                '(gimp-file-save RUN-NONINTERACTIVE img "{OUT}/sel_bool.png") '
                "(gimp-image-delete img))"
            ),
            outputs=(OutputCheck("sel_bool.png", "image", "filter"),),
        )
    )
    cases.append(
        CaseSpec(
            case_id="sel_grow_shrink_border",
            family="selections_transforms",
            binary="gimp-console",
            argv=_sf_args(
                "(let* ((img (car (gimp-image-new 240 240 RGB))) "
                '(lyr (car (gimp-layer-new img "B" 240 240 RGB-IMAGE 100.0 LAYER-MODE-NORMAL)))) '
                "(gimp-image-insert-layer img lyr 0 0) "
                "(gimp-context-set-foreground '(25 30 40)) (gimp-drawable-fill lyr FILL-FOREGROUND) "
                "(gimp-image-select-round-rectangle img CHANNEL-OP-REPLACE 40 40 160 160 20.0 20.0) "
                "(gimp-selection-grow img 8) "
                "(gimp-selection-shrink img 3) "
                "(gimp-selection-border img 10) "
                "(gimp-context-set-foreground '(245 190 45)) "
                "(gimp-drawable-edit-fill lyr FILL-FOREGROUND) "
                "(gimp-selection-none img) "
                '(gimp-file-save RUN-NONINTERACTIVE img "{OUT}/sel_border.png") '
                "(gimp-image-delete img))"
            ),
            outputs=(OutputCheck("sel_border.png", "image", "filter"),),
        )
    )
    cases.append(
        CaseSpec(
            case_id="transform_crop_and_resize",
            family="selections_transforms",
            binary="gimp-console",
            input_files=("photo_scene.png",),
            argv=_sf_args(
                '(let* ((img (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/photo_scene.png")))) '
                "(gimp-image-crop img 320 240 64 48) "
                "(gimp-image-resize img 380 280 30 20) "
                "(gimp-image-flatten img) "
                '(gimp-file-save RUN-NONINTERACTIVE img "{OUT}/crop_resize.png") '
                "(gimp-image-delete img))"
            ),
            outputs=(OutputCheck("crop_resize.png", "image", "strict"),),
        )
    )
    cases.append(
        CaseSpec(
            case_id="transform_scale_and_flip",
            family="selections_transforms",
            binary="gimp-console",
            input_files=("photo_scene.png",),
            argv=_sf_args(
                '(let* ((img (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/photo_scene.png")))) '
                "(gimp-context-set-interpolation INTERPOLATION-CUBIC) "
                "(gimp-image-scale img 300 225) "
                "(gimp-image-flip img ORIENTATION-HORIZONTAL) "
                "(gimp-image-flip img ORIENTATION-VERTICAL) "
                '(gimp-file-save RUN-NONINTERACTIVE img "{OUT}/scale_flip.png") '
                "(gimp-image-delete img))"
            ),
            outputs=(OutputCheck("scale_flip.png", "image", "transform"),),
        )
    )
    cases.append(
        CaseSpec(
            case_id="transform_rotate_and_perspective",
            family="selections_transforms",
            binary="gimp-console",
            input_files=("alpha_badge.png",),
            argv=_sf_args(
                '(let* ((img (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/alpha_badge.png"))) '
                "(lyr (vector-ref (car (gimp-image-get-layers img)) 0))) "
                "(gimp-context-set-interpolation INTERPOLATION-CUBIC) "
                "(gimp-item-transform-rotate lyr 0.5235987756 TRUE 160.0 120.0) "
                "(gimp-image-resize-to-layers img) "
                '(gimp-file-save RUN-NONINTERACTIVE img "{OUT}/rotated.png") '
                "(gimp-image-delete img) "
                '(let* ((img2 (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/alpha_badge.png"))) '
                "       (lyr2 (vector-ref (car (gimp-image-get-layers img2)) 0))) "
                "  (gimp-context-set-interpolation INTERPOLATION-CUBIC) "
                "  (gimp-item-transform-perspective lyr2 20.0 10.0 300.0 25.0 10.0 225.0 310.0 215.0) "
                "  (gimp-image-resize-to-layers img2) "
                '  (gimp-file-save RUN-NONINTERACTIVE img2 "{OUT}/persp.png") '
                "  (gimp-image-delete img2)))"
            ),
            outputs=(
                OutputCheck("rotated.png", "image", "transform"),
                OutputCheck("persp.png", "image", "transform"),
            ),
        )
    )

    # ------------------------------------------------------------------ 6. color_adjustments
    cases.append(
        CaseSpec(
            case_id="color_brightness_levels",
            family="color_adjustments",
            binary="gimp-console",
            input_files=("photo_scene.png",),
            argv=_sf_args(
                '(let* ((img (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/photo_scene.png"))) '
                "(lyr (vector-ref (car (gimp-image-get-layers img)) 0))) "
                "(gimp-drawable-brightness-contrast lyr 0.12 0.18) "
                "(gimp-drawable-levels lyr HISTOGRAM-VALUE 0.08 0.92 TRUE 1.25 0.02 0.98 TRUE) "
                '(gimp-file-save RUN-NONINTERACTIVE img "{OUT}/levels.png") '
                "(gimp-image-delete img))"
            ),
            outputs=(OutputCheck("levels.png", "image", "strict"),),
        )
    )
    cases.append(
        CaseSpec(
            case_id="color_curves_spline",
            family="color_adjustments",
            binary="gimp-console",
            input_files=("photo_scene.png",),
            argv=_sf_args(
                '(let* ((img (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/photo_scene.png"))) '
                "(lyr (vector-ref (car (gimp-image-get-layers img)) 0))) "
                "(gimp-drawable-curves-spline lyr HISTOGRAM-VALUE #(0.0 0.05 0.25 0.18 0.75 0.88 1.0 0.96)) "
                "(gimp-drawable-curves-spline lyr HISTOGRAM-RED #(0.0 0.0 0.5 0.62 1.0 1.0)) "
                '(gimp-file-save RUN-NONINTERACTIVE img "{OUT}/curves.png") '
                "(gimp-image-delete img))"
            ),
            outputs=(OutputCheck("curves.png", "image", "strict"),),
        )
    )
    cases.append(
        CaseSpec(
            case_id="color_hue_sat_balance",
            family="color_adjustments",
            binary="gimp-console",
            input_files=("photo_scene.png",),
            argv=_sf_args(
                '(let* ((img (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/photo_scene.png"))) '
                "(lyr (vector-ref (car (gimp-image-get-layers img)) 0))) "
                "(gimp-drawable-hue-saturation lyr HUE-RANGE-ALL 35.0 5.0 25.0 0.0) "
                "(gimp-drawable-color-balance lyr TRANSFER-MIDTONES TRUE 15.0 -10.0 20.0) "
                '(gimp-file-save RUN-NONINTERACTIVE img "{OUT}/huesat.png") '
                "(gimp-image-delete img))"
            ),
            outputs=(OutputCheck("huesat.png", "image", "filter"),),
        )
    )
    cases.append(
        CaseSpec(
            case_id="color_desaturate_posterize_threshold",
            family="color_adjustments",
            binary="gimp-console",
            input_files=("photo_scene.png",),
            argv=_sf_args(
                '(let* ((img (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/photo_scene.png"))) '
                "(lyr (vector-ref (car (gimp-image-get-layers img)) 0))) "
                "(gimp-drawable-desaturate lyr DESATURATE-LUMINANCE) "
                "(gimp-drawable-posterize lyr 6) "
                '(gimp-file-save RUN-NONINTERACTIVE img "{OUT}/desat_post.png") '
                "(gimp-drawable-threshold lyr HISTOGRAM-VALUE 0.45 1.0) "
                '(gimp-file-save RUN-NONINTERACTIVE img "{OUT}/thresh.png") '
                "(gimp-image-delete img))"
            ),
            outputs=(
                OutputCheck("desat_post.png", "image", "strict"),
                OutputCheck("thresh.png", "image", "strict"),
            ),
        )
    )
    cases.append(
        CaseSpec(
            case_id="color_histogram_and_precision",
            family="color_adjustments",
            binary="gimp-console",
            input_files=("photo_scene.png",),
            argv=_sf_args(
                '(let* ((img (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/photo_scene.png"))) '
                "(lyr (vector-ref (car (gimp-image-get-layers img)) 0)) "
                "(hval (gimp-drawable-histogram lyr HISTOGRAM-VALUE 0.0 1.0)) "
                "(hred (gimp-drawable-histogram lyr HISTOGRAM-RED 0.2 0.8))) "
                "(gimp-image-convert-precision img PRECISION-U16-NON-LINEAR) "
                '(gimp-file-save RUN-NONINTERACTIVE img "{OUT}/u16.png") '
                "(display (string-append "
                '  "{\\"val_mean\\":" (number->string (list-ref hval 0)) '
                '  ",\\"val_std\\":" (number->string (list-ref hval 1)) '
                '  ",\\"val_med\\":" (number->string (list-ref hval 2)) '
                '  ",\\"red_pct\\":" (number->string (list-ref hred 5)) "}")) '
                "(newline) "
                "(gimp-image-delete img))"
            ),
            outputs=(
                OutputCheck("", "json_stdout"),
                OutputCheck("u16.png", "image", "strict"),
            ),
        )
    )
    cases.append(
        CaseSpec(
            case_id="color_linear_light_and_profile_convert",
            family="color_adjustments",
            binary="gimp-console",
            input_files=("wide_gamut.png", "srgb.icc"),
            argv=_sf_args(
                "(begin "
                '(let* ((img (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/wide_gamut.png"))) '
                "       (bg (vector-ref (car (gimp-image-get-layers img)) 0))) "
                '  (gimp-image-convert-color-profile-from-file img "{IN}/srgb.icc" COLOR-RENDERING-INTENT-RELATIVE-COLORIMETRIC TRUE) '
                '  (file-png-export #:run-mode RUN-NONINTERACTIVE #:image img #:file "{OUT}/converted_srgb.png" #:include-color-profile TRUE) '
                "  (gimp-image-convert-precision img PRECISION-FLOAT-LINEAR) "
                '  (gimp-drawable-merge-new-filter bg "gegl:gaussian-blur" 0 LAYER-MODE-REPLACE 1.0 "std-dev-x" 6.0 "std-dev-y" 6.0) '
                '  (gimp-xcf-save 0 img "{OUT}/linear.xcf") '
                '  (file-png-export #:run-mode RUN-NONINTERACTIVE #:image img #:file "{OUT}/linear.png" #:include-color-profile TRUE) '
                "  (gimp-image-delete img)))"
            ),
            outputs=(
                OutputCheck("converted_srgb.png", "image", "filter"),
                OutputCheck("linear.xcf", "xcf"),
                OutputCheck("linear.png", "image", "filter"),
            ),
        )
    )

    # ------------------------------------------------------------------ 7. filters_blur_sharpen
    cases.append(
        CaseSpec(
            case_id="filter_gaussian_blur",
            family="filters_blur_sharpen",
            binary="gimp-console",
            input_files=("photo_scene.png",),
            argv=_sf_args(
                '(let* ((img (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/photo_scene.png"))) '
                "(lyr (vector-ref (car (gimp-image-get-layers img)) 0))) "
                '(gimp-drawable-merge-new-filter lyr "gegl:gaussian-blur" 0 LAYER-MODE-REPLACE 1.0 '
                '  "std-dev-x" 4.5 "std-dev-y" 2.0) '
                '(gimp-file-save RUN-NONINTERACTIVE img "{OUT}/gblur.png") '
                "(gimp-image-delete img))"
            ),
            outputs=(OutputCheck("gblur.png", "image", "filter"),),
        )
    )
    cases.append(
        CaseSpec(
            case_id="filter_motion_blur",
            family="filters_blur_sharpen",
            binary="gimp-console",
            input_files=("photo_scene.png",),
            argv=_sf_args(
                '(let* ((img (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/photo_scene.png"))) '
                "(lyr (vector-ref (car (gimp-image-get-layers img)) 0))) "
                '(gimp-drawable-merge-new-filter lyr "gegl:motion-blur-linear" 0 LAYER-MODE-REPLACE 1.0 '
                '  "length" 14.0 "angle" 30.0) '
                '(gimp-file-save RUN-NONINTERACTIVE img "{OUT}/mblur.png") '
                "(gimp-image-delete img))"
            ),
            outputs=(OutputCheck("mblur.png", "image", "filter"),),
        )
    )
    cases.append(
        CaseSpec(
            case_id="filter_pixelize_median",
            family="filters_blur_sharpen",
            binary="gimp-console",
            input_files=("photo_scene.png",),
            argv=_sf_args(
                '(let* ((img (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/photo_scene.png"))) '
                "(lyr (vector-ref (car (gimp-image-get-layers img)) 0))) "
                '(gimp-drawable-merge-new-filter lyr "gegl:pixelize" 0 LAYER-MODE-REPLACE 1.0 '
                '  "size-x" 8 "size-y" 8) '
                '(gimp-file-save RUN-NONINTERACTIVE img "{OUT}/pixelize.png") '
                "(gimp-image-delete img))"
            ),
            outputs=(OutputCheck("pixelize.png", "image", "filter"),),
        )
    )
    cases.append(
        CaseSpec(
            case_id="filter_unsharp_mask",
            family="filters_blur_sharpen",
            binary="gimp-console",
            input_files=("photo_scene.png",),
            argv=_sf_args(
                '(let* ((img (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/photo_scene.png"))) '
                "(lyr (vector-ref (car (gimp-image-get-layers img)) 0))) "
                '(gimp-drawable-merge-new-filter lyr "gegl:unsharp-mask" 0 LAYER-MODE-REPLACE 1.0 '
                '  "std-dev" 2.5 "scale" 1.2 "threshold" 0.02) '
                '(gimp-file-save RUN-NONINTERACTIVE img "{OUT}/unsharp.png") '
                "(gimp-image-delete img))"
            ),
            outputs=(OutputCheck("unsharp.png", "image", "filter"),),
        )
    )

    # ------------------------------------------------------------------ 8. filters_edge_distort
    cases.append(
        CaseSpec(
            case_id="filter_edge_sobel",
            family="filters_edge_distort",
            binary="gimp-console",
            input_files=("photo_scene.png",),
            argv=_sf_args(
                '(let* ((img (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/photo_scene.png"))) '
                "(lyr (vector-ref (car (gimp-image-get-layers img)) 0))) "
                '(gimp-drawable-merge-new-filter lyr "gegl:edge-sobel" 0 LAYER-MODE-REPLACE 1.0 '
                '  "horizontal" TRUE "vertical" TRUE "keep-sign" FALSE) '
                '(gimp-file-save RUN-NONINTERACTIVE img "{OUT}/sobel.png") '
                "(gimp-image-delete img))"
            ),
            outputs=(OutputCheck("sobel.png", "image", "filter"),),
        )
    )
    cases.append(
        CaseSpec(
            case_id="filter_emboss",
            family="filters_edge_distort",
            binary="gimp-console",
            input_files=("gray_pattern.png",),
            argv=_sf_args(
                '(let* ((img (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/gray_pattern.png"))) '
                "(lyr (vector-ref (car (gimp-image-get-layers img)) 0))) "
                '(gimp-drawable-merge-new-filter lyr "gegl:emboss" 0 LAYER-MODE-REPLACE 1.0 '
                '  "azimuth" 45.0 "elevation" 35.0 "depth" 20) '
                '(gimp-file-save RUN-NONINTERACTIVE img "{OUT}/emboss.png") '
                "(gimp-image-delete img))"
            ),
            outputs=(OutputCheck("emboss.png", "image", "filter"),),
        )
    )
    cases.append(
        CaseSpec(
            case_id="filter_ripple_distort",
            family="filters_edge_distort",
            binary="gimp-console",
            input_files=("photo_scene.png",),
            argv=_sf_args(
                '(let* ((img (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/photo_scene.png"))) '
                "(lyr (vector-ref (car (gimp-image-get-layers img)) 0))) "
                '(gimp-drawable-merge-new-filter lyr "gegl:ripple" 0 LAYER-MODE-REPLACE 1.0 '
                '  "amplitude" 12.0 "period" 60.0 "phi" 0.0 "angle" 15.0) '
                '(gimp-file-save RUN-NONINTERACTIVE img "{OUT}/ripple.png") '
                "(gimp-image-delete img))"
            ),
            outputs=(OutputCheck("ripple.png", "image", "transform"),),
        )
    )
    cases.append(
        CaseSpec(
            case_id="filter_vignette",
            family="filters_edge_distort",
            binary="gimp-console",
            input_files=("photo_scene.png",),
            argv=_sf_args(
                '(let* ((img (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/photo_scene.png"))) '
                "(lyr (vector-ref (car (gimp-image-get-layers img)) 0))) "
                '(gimp-drawable-merge-new-filter lyr "gegl:vignette" 0 LAYER-MODE-REPLACE 1.0 '
                '  "radius" 1.1 "softness" 0.65) '
                '(gimp-file-save RUN-NONINTERACTIVE img "{OUT}/vignette.png") '
                "(gimp-image-delete img))"
            ),
            outputs=(OutputCheck("vignette.png", "image", "filter"),),
        )
    )

    # ------------------------------------------------------------------ 9. text_drawing
    cases.append(
        CaseSpec(
            case_id="text_layer_dejavu_sans",
            family="text_drawing",
            binary="gimp-console",
            argv=_sf_args(
                "(let* ((img (car (gimp-image-new 420 160 RGB))) "
                '(bg (car (gimp-layer-new img "BG" 420 160 RGB-IMAGE 100.0 LAYER-MODE-NORMAL))) '
                '(font (car (gimp-font-get-by-name "DejaVu Sans Book")))) '
                "(gimp-image-insert-layer img bg 0 0) "
                "(gimp-context-set-foreground '(248 248 244)) (gimp-drawable-fill bg FILL-FOREGROUND) "
                "(gimp-context-set-foreground '(22 48 92)) "
                '(let ((tl (car (gimp-text-layer-new img "GIMP 3.0 Text" font 36.0 UNIT-PIXEL)))) '
                "  (gimp-image-insert-layer img tl 0 0) "
                "  (gimp-layer-set-offsets tl 24 50)) "
                '(gimp-xcf-save 0 img "{OUT}/text.xcf") '
                '(gimp-file-save RUN-NONINTERACTIVE img "{OUT}/text.png") '
                "(gimp-image-delete img))"
            ),
            outputs=(
                OutputCheck("text.xcf", "xcf"),
                OutputCheck("text.png", "image", "text"),
            ),
        )
    )
    cases.append(
        CaseSpec(
            case_id="text_multiline_serif_mono",
            family="text_drawing",
            binary="gimp-console",
            argv=_sf_args(
                "(let* ((img (car (gimp-image-new 380 200 RGB))) "
                '(bg (car (gimp-layer-new img "BG" 380 200 RGB-IMAGE 100.0 LAYER-MODE-NORMAL))) '
                '(f1 (car (gimp-font-get-by-name "DejaVu Serif Book"))) '
                '(f2 (car (gimp-font-get-by-name "DejaVu Sans Mono Book")))) '
                "(gimp-image-insert-layer img bg 0 0) "
                "(gimp-context-set-foreground '(20 26 36)) (gimp-drawable-fill bg FILL-FOREGROUND) "
                "(gimp-context-set-foreground '(240 205 90)) "
                '(let ((t1 (car (gimp-text-layer-new img "Heading Line" f1 28.0 UNIT-PIXEL)))) '
                "  (gimp-image-insert-layer img t1 0 0) (gimp-layer-set-offsets t1 24 24)) "
                "(gimp-context-set-foreground '(170 225 240)) "
                '(let ((t2 (car (gimp-text-layer-new img "code: 12345" f2 22.0 UNIT-PIXEL)))) '
                "  (gimp-image-insert-layer img t2 0 0) (gimp-layer-set-offsets t2 24 100)) "
                '(gimp-file-save RUN-NONINTERACTIVE img "{OUT}/fonts.png") '
                "(gimp-image-delete img))"
            ),
            outputs=(OutputCheck("fonts.png", "image", "text"),),
        )
    )
    cases.append(
        CaseSpec(
            case_id="drawing_gradient_and_brush",
            family="text_drawing",
            binary="gimp-console",
            argv=_sf_args(
                "(let* ((img (car (gimp-image-new 256 256 RGB))) "
                '(lyr (car (gimp-layer-new img "Paint" 256 256 RGB-IMAGE 100.0 LAYER-MODE-NORMAL)))) '
                "(gimp-image-insert-layer img lyr 0 0) "
                "(gimp-context-set-foreground '(30 60 180)) "
                "(gimp-context-set-background '(245 210 90)) "
                "(gimp-drawable-edit-gradient-fill lyr GRADIENT-LINEAR 0.0 FALSE 1 0.0 TRUE 0.0 0.0 255.0 255.0) "
                "(gimp-context-set-foreground '(220 40 40)) "
                "(gimp-context-set-brush-size 16.0) "
                "(gimp-pencil lyr #(30.0 210.0 128.0 40.0 225.0 210.0)) "
                '(gimp-file-save RUN-NONINTERACTIVE img "{OUT}/paint.png") '
                "(gimp-image-delete img))"
            ),
            outputs=(OutputCheck("paint.png", "image", "filter"),),
        )
    )
    cases.append(
        CaseSpec(
            case_id="vectors_bezier_path_stroke",
            family="text_drawing",
            binary="gimp-console",
            argv=_sf_args(
                "(let* ((img (car (gimp-image-new 260 200 RGB))) "
                '(lyr (car (gimp-layer-new img "BG" 260 200 RGB-IMAGE 100.0 LAYER-MODE-NORMAL))) '
                '(path (car (gimp-path-new img "CurvePath")))) '
                "(gimp-image-insert-layer img lyr 0 0) "
                "(gimp-context-set-foreground '(250 250 250)) (gimp-drawable-fill lyr FILL-FOREGROUND) "
                "(gimp-image-insert-path img path 0 0) "
                "(gimp-path-stroke-new-from-points path PATH-STROKE-TYPE-BEZIER "
                "  #(20.0 160.0 20.0 160.0 80.0 20.0 130.0 40.0 180.0 60.0 240.0 160.0) FALSE) "
                "(gimp-context-set-foreground '(25 140 75)) "
                "(gimp-context-set-line-width 5.0) "
                "(gimp-drawable-edit-stroke-item lyr path) "
                '(gimp-xcf-save 0 img "{OUT}/path.xcf") '
                '(gimp-file-save RUN-NONINTERACTIVE img "{OUT}/path.png") '
                "(gimp-image-delete img))"
            ),
            outputs=(
                OutputCheck("path.xcf", "xcf"),
                OutputCheck("path.png", "image", "filter"),
            ),
        )
    )

    # ------------------------------------------------------------------ 10. io_formats
    cases.append(
        CaseSpec(
            case_id="io_jpeg_quality_roundtrip",
            family="io_formats",
            binary="gimp-console",
            input_files=("photo_scene.png",),
            argv=_sf_args(
                '(let* ((img (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/photo_scene.png")))) '
                '(file-jpeg-export #:run-mode RUN-NONINTERACTIVE #:image img #:file "{OUT}/q90.jpg" #:quality 0.90) '
                '(file-jpeg-export #:run-mode RUN-NONINTERACTIVE #:image img #:file "{OUT}/q55.jpg" #:quality 0.55) '
                "(gimp-image-delete img))"
            ),
            outputs=(
                OutputCheck("q90.jpg", "image", "lossy"),
                OutputCheck("q55.jpg", "image", "lossy"),
            ),
        )
    )
    cases.append(
        CaseSpec(
            case_id="io_tiff_rgba_roundtrip",
            family="io_formats",
            binary="gimp-console",
            input_files=("alpha_badge.png",),
            argv=_sf_args(
                '(let* ((img (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/alpha_badge.png")))) '
                '(file-tiff-export #:run-mode RUN-NONINTERACTIVE #:image img #:file "{OUT}/badge.tif" #:compression "lzw") '
                "(gimp-image-delete img))"
            ),
            outputs=(
                OutputCheck(
                    "badge.tif", "image", "strict", expected_tiff_compression=5
                ),
            ),
        )
    )
    cases.append(
        CaseSpec(
            case_id="io_webp_lossless_and_lossy",
            family="io_formats",
            binary="gimp-console",
            input_files=("alpha_badge.png", "photo_scene.png"),
            argv=_sf_args(
                "(begin "
                '(let* ((img (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/alpha_badge.png")))) '
                '  (file-webp-export #:run-mode RUN-NONINTERACTIVE #:image img #:file "{OUT}/lossless.webp" #:lossless TRUE) '
                '  (file-webp-export #:run-mode RUN-NONINTERACTIVE #:image img #:file "{OUT}/lossy.webp" #:lossless FALSE #:quality 85.0) '
                "  (gimp-image-delete img)) "
                '(let* ((img2 (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/photo_scene.png")))) '
                '  (file-webp-export #:run-mode RUN-NONINTERACTIVE #:image img2 #:file "{OUT}/photo_q85.webp" #:lossless FALSE #:quality 85.0) '
                '  (file-webp-export #:run-mode RUN-NONINTERACTIVE #:image img2 #:file "{OUT}/photo_q30.webp" #:lossless FALSE #:quality 30.0) '
                "  (gimp-image-delete img2)))"
            ),
            outputs=(
                OutputCheck("lossless.webp", "image", "strict"),
                OutputCheck("lossy.webp", "image", "lossy"),
                OutputCheck("photo_q85.webp", "image", "filter"),
                OutputCheck("photo_q30.webp", "image", "lossy"),
            ),
        )
    )
    cases.append(
        CaseSpec(
            case_id="io_psd_export_and_import",
            family="io_formats",
            binary="gimp-console",
            input_files=("layered_src.xcf", "multi_layer.psd"),
            argv=_sf_args(
                '(let* ((img1 (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/layered_src.xcf")))) '
                '(file-psd-export #:run-mode RUN-NONINTERACTIVE #:image img1 #:file "{OUT}/exported.psd") '
                "(gimp-image-delete img1)) "
                '(let* ((img2 (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/multi_layer.psd")))) '
                '(gimp-file-save RUN-NONINTERACTIVE img2 "{OUT}/from_psd.png") '
                "(gimp-image-delete img2))"
            ),
            outputs=(
                OutputCheck("exported.psd", "psd"),
                OutputCheck("from_psd.png", "image", "filter"),
            ),
        )
    )
    cases.append(
        CaseSpec(
            case_id="io_bmp_ppm_tga_gif",
            family="io_formats",
            binary="gimp-console",
            input_files=("photo_scene.png",),
            argv=_sf_args(
                '(let* ((img (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/photo_scene.png")))) '
                "(gimp-image-scale img 192 144) "
                '(gimp-file-save RUN-NONINTERACTIVE img "{OUT}/out.bmp") '
                '(gimp-file-save RUN-NONINTERACTIVE img "{OUT}/out.ppm") '
                '(gimp-file-save RUN-NONINTERACTIVE img "{OUT}/out.tga") '
                '(gimp-image-convert-indexed img CONVERT-DITHER-NONE CONVERT-PALETTE-GENERATE 256 FALSE FALSE "") '
                '(gimp-file-save RUN-NONINTERACTIVE img "{OUT}/out.gif") '
                "(gimp-image-delete img))"
            ),
            outputs=(
                OutputCheck("out.bmp", "image", "transform"),
                OutputCheck("out.ppm", "image", "transform"),
                OutputCheck("out.tga", "image", "transform"),
                OutputCheck("out.gif", "image", "lossy"),
            ),
        )
    )
    cases.append(
        CaseSpec(
            case_id="io_svg_import_and_pdf_export",
            family="io_formats",
            binary="gimp-console",
            input_files=("vector_logo.svg",),
            argv=_sf_args(
                '(let* ((img (car (file-svg-load RUN-NONINTERACTIVE "{IN}/vector_logo.svg" 96.0 320 240 0)))) '
                '(gimp-file-save RUN-NONINTERACTIVE img "{OUT}/svg_raster.png") '
                '(gimp-file-save RUN-NONINTERACTIVE img "{OUT}/svg_out.pdf") '
                "(gimp-image-delete img))"
            ),
            outputs=(
                OutputCheck("svg_raster.png", "image", "vector"),
                OutputCheck("svg_out.pdf", "pdf"),
            ),
        )
    )
    cases.append(
        CaseSpec(
            case_id="io_raster_imports_roundtrip",
            family="io_formats",
            binary="gimp-console",
            input_files=(
                "src_photo.jpg",
                "src_badge.tif",
                "src_badge.webp",
                "src_sample.bmp",
                "src_sample.ppm",
                "src_sample.tga",
                "src_sample.gif",
            ),
            argv=_sf_args(
                "(begin "
                '(let* ((i1 (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/src_photo.jpg")))) '
                "  (gimp-image-flip i1 ORIENTATION-HORIZONTAL) "
                '  (gimp-file-save RUN-NONINTERACTIVE i1 "{OUT}/from_jpg.png") (gimp-image-delete i1)) '
                '(let* ((i2 (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/src_badge.tif")))) '
                "  (gimp-image-flip i2 ORIENTATION-VERTICAL) "
                '  (gimp-file-save RUN-NONINTERACTIVE i2 "{OUT}/from_tif.png") (gimp-image-delete i2)) '
                '(let* ((i3 (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/src_badge.webp")))) '
                "  (gimp-image-flip i3 ORIENTATION-HORIZONTAL) "
                '  (gimp-file-save RUN-NONINTERACTIVE i3 "{OUT}/from_webp.png") (gimp-image-delete i3)) '
                '(let* ((i4 (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/src_sample.bmp")))) '
                '  (gimp-file-save RUN-NONINTERACTIVE i4 "{OUT}/from_bmp.png") (gimp-image-delete i4)) '
                '(let* ((i5 (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/src_sample.ppm")))) '
                '  (gimp-file-save RUN-NONINTERACTIVE i5 "{OUT}/from_ppm.png") (gimp-image-delete i5)) '
                '(let* ((i6 (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/src_sample.tga")))) '
                '  (gimp-file-save RUN-NONINTERACTIVE i6 "{OUT}/from_tga.png") (gimp-image-delete i6)) '
                '(let* ((i7 (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/src_sample.gif")))) '
                '  (gimp-file-save RUN-NONINTERACTIVE i7 "{OUT}/from_gif.png") (gimp-image-delete i7)))'
            ),
            outputs=(
                OutputCheck("from_jpg.png", "image", "lossy"),
                OutputCheck("from_tif.png", "image", "strict"),
                OutputCheck("from_webp.png", "image", "strict"),
                OutputCheck("from_bmp.png", "image", "strict"),
                OutputCheck("from_ppm.png", "image", "strict"),
                OutputCheck("from_tga.png", "image", "strict"),
                OutputCheck("from_gif.png", "image", "filter"),
            ),
        )
    )
    cases.append(
        CaseSpec(
            case_id="io_pdf_import_roundtrip",
            family="io_formats",
            binary="gimp-console",
            input_files=("src_doc.pdf",),
            argv=_sf_args(
                '(let* ((img (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/src_doc.pdf")))) '
                "(gimp-image-flip img ORIENTATION-HORIZONTAL) "
                '(gimp-file-save RUN-NONINTERACTIVE img "{OUT}/from_pdf.png") '
                "(gimp-image-delete img))"
            ),
            outputs=(OutputCheck("from_pdf.png", "image", "vector"),),
        )
    )

    # ------------------------------------------------------------------ 11. metadata_roundtrip
    cases.append(
        CaseSpec(
            case_id="meta_resolution_roundtrip",
            family="metadata_roundtrip",
            binary="gimp-console",
            input_files=("photo_scene.png",),
            argv=_sf_args(
                '(let* ((img (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/photo_scene.png")))) '
                "(gimp-image-set-resolution img 300.0 300.0) "
                '(gimp-xcf-save 0 img "{OUT}/res300.xcf") '
                '(file-png-export #:run-mode RUN-NONINTERACTIVE #:image img #:file "{OUT}/res300.png" #:include-color-profile TRUE) '
                '(file-tiff-export #:run-mode RUN-NONINTERACTIVE #:image img #:file "{OUT}/res300.tif" #:compression "lzw" #:include-color-profile TRUE) '
                '(file-jpeg-export #:run-mode RUN-NONINTERACTIVE #:image img #:file "{OUT}/res300.jpg" #:quality 0.88 #:include-color-profile TRUE) '
                "(gimp-image-delete img)) "
                '(let* ((img2 (car (gimp-file-load RUN-NONINTERACTIVE "{OUT}/res300.xcf"))) '
                "(res (gimp-image-get-resolution img2)) "
                '(img3 (car (gimp-file-load RUN-NONINTERACTIVE "{OUT}/res300.png"))) '
                "(res3 (gimp-image-get-resolution img3))) "
                '(display (string-append "{\\"xres\\":" (number->string (car res)) '
                '  ",\\"yres\\":" (number->string (cadr res)) '
                '  ",\\"png_xres\\":" (number->string (car res3)) '
                '  ",\\"png_yres\\":" (number->string (cadr res3)) "}")) (newline) '
                "(gimp-image-delete img2) "
                "(gimp-image-delete img3))"
            ),
            outputs=(
                OutputCheck("res300.xcf", "xcf"),
                OutputCheck("res300.png", "image", "strict"),
                OutputCheck(
                    "res300.tif", "image", "strict", expected_tiff_compression=5
                ),
                OutputCheck("res300.jpg", "image", "lossy"),
                OutputCheck("", "json_stdout"),
            ),
        )
    )
    cases.append(
        CaseSpec(
            case_id="meta_guides_and_parasites",
            family="metadata_roundtrip",
            binary="gimp-console",
            argv=_sf_args(
                "(let* ((img (car (gimp-image-new 200 150 RGB))) "
                '(lyr (car (gimp-layer-new img "BG" 200 150 RGB-IMAGE 100.0 LAYER-MODE-NORMAL)))) '
                "(gimp-image-insert-layer img lyr 0 0) "
                "(gimp-image-add-hguide img 40) "
                "(gimp-image-add-vguide img 110) "
                '(gimp-image-attach-parasite img (list "gimp-comment" 1 "GIMP-META-CHECK")) '
                '(gimp-xcf-save 0 img "{OUT}/meta.xcf") '
                "(gimp-image-delete img)) "
                '(let* ((img2 (car (gimp-file-load RUN-NONINTERACTIVE "{OUT}/meta.xcf"))) '
                "(g1 (car (gimp-image-find-next-guide img2 0))) "
                "(g2 (car (gimp-image-find-next-guide img2 g1))) "
                '(p (car (gimp-image-get-parasite img2 "gimp-comment")))) '
                '(display (string-append "{\\"has_g1\\":" (if (> g1 0) "true" "false") '
                '  ",\\"has_g2\\":" (if (> g2 0) "true" "false") '
                '  ",\\"pname\\":\\"" (car p) "\\"}")) (newline) '
                "(gimp-image-delete img2))"
            ),
            outputs=(
                OutputCheck("meta.xcf", "xcf"),
                OutputCheck("", "json_stdout"),
            ),
        )
    )
    cases.append(
        CaseSpec(
            case_id="meta_indexed_colormap_roundtrip",
            family="metadata_roundtrip",
            binary="gimp-console",
            input_files=("gray_pattern.png",),
            argv=_sf_args(
                '(let* ((img (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/gray_pattern.png")))) '
                "(gimp-image-convert-rgb img) "
                '(gimp-image-convert-indexed img CONVERT-DITHER-NONE CONVERT-PALETTE-GENERATE 16 FALSE FALSE "") '
                '(gimp-xcf-save 0 img "{OUT}/idx.xcf") '
                '(gimp-file-save RUN-NONINTERACTIVE img "{OUT}/idx.png") '
                "(gimp-image-delete img))"
            ),
            outputs=(
                OutputCheck("idx.xcf", "xcf"),
                OutputCheck("idx.png", "image", "filter"),
            ),
        )
    )

    # ------------------------------------------------------------------ 12. negative_robustness
    cases.append(
        CaseSpec(
            case_id="neg_corrupt_png",
            family="negative_robustness",
            binary="gimp-console",
            input_files=("photo_scene.png", "corrupt.png"),
            argv=_sf_args(
                "(begin "
                '(let* ((ok (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/photo_scene.png")))) '
                '  (gimp-file-save RUN-NONINTERACTIVE ok "{OUT}/sentinel.png") '
                "  (gimp-image-delete ok)) "
                '(gimp-file-load RUN-NONINTERACTIVE "{IN}/corrupt.png") '
                '(display "UNEXPECTED_LOAD_SUCCESS\\n"))'
            ),
            outputs=(OutputCheck("sentinel.png", "image", "strict"),),
            expect_exit="nonzero",
            extra_check="file_error:corrupt.png",
        )
    )
    cases.append(
        CaseSpec(
            case_id="neg_corrupt_xcf",
            family="negative_robustness",
            binary="gimp-console",
            input_files=("layered_src.xcf", "corrupt.xcf"),
            argv=_sf_args(
                "(begin "
                '(let* ((ok (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/layered_src.xcf")))) '
                '  (gimp-file-save RUN-NONINTERACTIVE ok "{OUT}/sentinel.png") '
                "  (gimp-image-delete ok)) "
                '(gimp-file-load RUN-NONINTERACTIVE "{IN}/corrupt.xcf") '
                '(display "UNEXPECTED_LOAD_SUCCESS\\n"))'
            ),
            outputs=(OutputCheck("sentinel.png", "image", "strict"),),
            expect_exit="nonzero",
            extra_check="file_error:corrupt.xcf",
        )
    )
    cases.append(
        CaseSpec(
            case_id="neg_missing_file",
            family="negative_robustness",
            binary="gimp-console",
            input_files=("photo_scene.png",),
            argv=_sf_args(
                "(begin "
                '(let* ((ok (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/photo_scene.png")))) '
                '  (gimp-file-save RUN-NONINTERACTIVE ok "{OUT}/sentinel.png") '
                "  (gimp-image-delete ok)) "
                '(gimp-file-load RUN-NONINTERACTIVE "{IN}/does_not_exist.png") '
                '(display "UNEXPECTED_LOAD_SUCCESS\\n"))'
            ),
            outputs=(OutputCheck("sentinel.png", "image", "strict"),),
            expect_exit="nonzero",
            extra_check="file_error:does_not_exist.png",
        )
    )
    cases.append(
        CaseSpec(
            case_id="neg_bad_flag",
            family="negative_robustness",
            binary="gimp-console",
            argv=("--definitely-not-a-valid-gimp-option-xyz",),
            expect_exit="nonzero",
            extra_check="flag_error:--definitely-not-a-valid-gimp-option-xyz",
        )
    )
    cases.append(
        CaseSpec(
            case_id="neg_bad_interpreter",
            family="negative_robustness",
            binary="gimp-console",
            argv=(
                "-i",
                "--batch-interpreter=nonexistent-interp-xyz",
                "-b",
                '(display "UNEXPECTED_BAD_INTERP_EXEC\\n")',
                "--quit",
            ),
            expect_exit="nonzero",
            extra_check="interp_error:nonexistent-interp-xyz",
        )
    )
    cases.append(
        CaseSpec(
            case_id="neg_missing_interpreter",
            family="negative_robustness",
            binary="gimp-console",
            argv=("-i", "-b", '(display "HELLO")', "--quit"),
            expect_exit="nonzero",
            extra_check="missing_interp",
        )
    )
    cases.append(
        CaseSpec(
            case_id="neg_invalid_scheme",
            family="negative_robustness",
            binary="gimp-console",
            input_files=("photo_scene.png",),
            argv=_sf_args(
                "(begin "
                '(let* ((ok (car (gimp-file-load RUN-NONINTERACTIVE "{IN}/photo_scene.png")))) '
                '  (gimp-file-save RUN-NONINTERACTIVE ok "{OUT}/sentinel.png") '
                "  (gimp-image-delete ok)) "
                "(nonexistent-gimp-proc-xyz 123) "
                '(display "UNEXPECTED_SCHEME_SUCCESS\\n"))'
            ),
            outputs=(OutputCheck("sentinel.png", "image", "strict"),),
            expect_exit="nonzero",
            extra_check="scheme_error:nonexistent-gimp-proc-xyz",
        )
    )

    return tuple(cases)


def _communicate_with_rss_cap(
    proc: subprocess.Popen,
    timeout: float,
    uid: int | None,
    rss_limit_bytes: int,
) -> tuple[bytes, bytes, bool, bool, int]:
    """Drain stdout/stderr concurrently up to MAX_STREAM_BYTES while monitoring physical VmRSS."""
    end = time.monotonic() + timeout
    bufs = [bytearray(), bytearray()]
    streams = (proc.stdout, proc.stderr)
    sel = selectors.DefaultSelector()
    timed_out = False
    rss_exceeded = False
    peak_rss = 0
    try:
        for idx, stream in enumerate(streams):
            if stream is not None:
                os.set_blocking(stream.fileno(), False)
                sel.register(stream, selectors.EVENT_READ, data=idx)
        while sel.get_map() or proc.poll() is None:
            now = time.monotonic()
            rem = end - now
            if rem <= 0:
                timed_out = True
                break
            if uid is not None and rss_limit_bytes > 0:
                _, cur_rss = live_user_pids_and_rss(uid)
                peak_rss = max(peak_rss, cur_rss)
                if cur_rss > rss_limit_bytes:
                    rss_exceeded = True
                    break
            wait_s = min(RSS_POLL_INTERVAL, rem)
            if sel.get_map():
                events = sel.select(timeout=wait_s)
                for key, _ in events:
                    idx = key.data
                    try:
                        chunk = os.read(key.fd, 65536)
                    except BlockingIOError:
                        continue
                    if not chunk:
                        sel.unregister(key.fileobj)
                        key.fileobj.close()
                        continue
                    keep = MAX_STREAM_BYTES - len(bufs[idx])
                    if keep > 0:
                        bufs[idx].extend(chunk[:keep])
            else:
                time.sleep(wait_s)
        if not timed_out and not rss_exceeded:
            rem = max(0.0, end - time.monotonic())
            try:
                proc.wait(timeout=rem)
            except subprocess.TimeoutExpired:
                timed_out = True
    finally:
        sel.close()
        for stream in streams:
            if stream is not None and not stream.closed:
                stream.close()
    return bytes(bufs[0]), bytes(bufs[1]), timed_out, rss_exceeded, peak_rss


def _run_process(
    binary_path: Path,
    case: CaseSpec,
    fixtures_dir: Path,
    run_parent: Path,
    *,
    uid: int | None,
    timeout: float,
    rss_limit_bytes: int,
    net_prefix: tuple[str, ...],
) -> RunResult:
    """Execute one case cleanly in a fresh directory with optional UID + net + RSS isolation."""
    base = Path(tempfile.mkdtemp(prefix=f"{case.case_id}_", dir=str(run_parent)))
    in_dir = base / "in"
    out_dir = base / "out"
    home_dir = base / "home"
    tmp_dir = base / "tmp"
    xdg_config = base / "xdg_config"
    xdg_cache = base / "xdg_cache"
    xdg_data = base / "xdg_data"
    in_dir.mkdir(mode=0o755)
    for d in (out_dir, home_dir, tmp_dir, xdg_config, xdg_cache, xdg_data):
        d.mkdir(mode=0o700)

    for rel in case.input_files:
        src = fixtures_dir / rel
        if not src.is_file():
            shutil.rmtree(base, ignore_errors=True)
            raise EvaluationError(f"fixture missing for {case.case_id}: {src}")
        shutil.copy2(src, in_dir / rel)
        os.chmod(in_dir / rel, 0o444)

    if uid is not None and os.geteuid() == 0:
        os.chmod(base, 0o711)
        os.chmod(in_dir, 0o555)
        for d in (out_dir, home_dir, tmp_dir, xdg_config, xdg_cache, xdg_data):
            chown_tree(d, uid, uid)
    else:
        os.chmod(base, 0o700)

    argv = [
        arg.replace("{IN}", str(in_dir)).replace("{OUT}", str(out_dir))
        for arg in case.argv
    ]
    cmd = [*net_prefix, str(binary_path), *argv]
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(home_dir),
        "TMPDIR": str(tmp_dir),
        "XDG_CONFIG_HOME": str(xdg_config),
        "XDG_CACHE_HOME": str(xdg_cache),
        "XDG_DATA_HOME": str(xdg_data),
        "LC_ALL": "C.UTF-8",
        "LANG": "C.UTF-8",
        "GEGL_USE_OPENCL": "no",
        "OMP_NUM_THREADS": "1",
        "GEGL_THREADS": "1",
        "BABL_TOLERANCE": "0.0",
    }

    t0 = time.monotonic()
    as_user = (
        {"user": uid, "group": uid, "extra_groups": []}
        if (uid is not None and os.geteuid() == 0)
        else {}
    )
    stdin_payload: bytes | None = None
    if case.stdin_text is not None:
        stdin_payload = (
            case.stdin_text.replace("{IN}", str(in_dir))
            .replace("{OUT}", str(out_dir))
            .encode("utf-8")
        )
    try:
        proc = subprocess.Popen(
            cmd,
            cwd=str(out_dir),
            env=env,
            stdin=subprocess.PIPE if stdin_payload is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
            **as_user,
        )
        if stdin_payload is not None and proc.stdin is not None:
            try:
                proc.stdin.write(stdin_payload)
                proc.stdin.close()
            except BrokenPipeError:
                pass
    except OSError as exc:
        if uid is not None and exc.errno in CANDIDATE_EXEC_ERRNOS:
            return RunResult(
                rc=None,
                stdout=b"",
                stderr=str(exc).encode(),
                exec_error=str(exc),
                seconds=time.monotonic() - t0,
                out_dir=out_dir,
                _cleanup_dir=base,
            )
        shutil.rmtree(base, ignore_errors=True)
        raise EvaluationError(
            f"failed to spawn {binary_path} for {case.case_id}: {exc}"
        ) from exc

    stdout, stderr, timed_out, rss_exceeded, peak_rss = _communicate_with_rss_cap(
        proc, timeout, uid, rss_limit_bytes
    )
    leftover = False
    if (
        not timed_out
        and not rss_exceeded
        and uid is not None
        and os.geteuid() == 0
        and detect_leftover_user_procs(uid)
    ):
        leftover = True
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass
    if uid is not None and os.geteuid() == 0:
        kill_user(uid)
        clean_user_temp(uid)
        os.chmod(base, 0o700)
        for d in (out_dir, home_dir, tmp_dir, xdg_config, xdg_cache, xdg_data):
            chown_tree(d, 0, 0)

    rc = (
        None
        if (timed_out or rss_exceeded)
        else (proc.returncode if proc.returncode >= 0 else 128 - proc.returncode)
    )
    return RunResult(
        rc=rc,
        stdout=stdout,
        stderr=stderr,
        timed_out=timed_out,
        rss_exceeded=rss_exceeded,
        peak_rss_bytes=peak_rss,
        leftover_procs=leftover,
        seconds=round(time.monotonic() - t0, 3),
        out_dir=out_dir,
        _cleanup_dir=base,
    )


def _safe_output_path(out_dir: Path, filename: str) -> Path | None:
    """Resolve an output file strictly inside `out_dir` without following external symlinks."""
    p = out_dir / filename
    try:
        st = p.lstat()
    except OSError:
        return None
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        return None
    return p


def _extract_last_json_line(raw: bytes) -> str:
    """Extract the unique JSON measurement object from stdout (single-line or multiline).

    Rejects multiple top-level JSON objects (including contradictory multiline reports) while
    preserving tolerance for unrelated non-JSON log lines.
    """
    text = raw.decode("utf-8", errors="replace")
    dec = json.JSONDecoder()
    objs: list[str] = []
    pos = 0
    n = len(text)
    while pos < n:
        idx = text.find("{", pos)
        if idx == -1:
            break
        try:
            obj, end = dec.raw_decode(text, idx)
            if isinstance(obj, dict):
                objs.append(text[idx:end])
                pos = end
                if len(objs) > 1:
                    return f"__AMBIGUOUS_MULTIPLE_JSON_REPORTS__ ({len(objs)}+ JSON objects emitted)"
                continue
        except (ValueError, RecursionError):
            pass
        pos = idx + 1
    if len(objs) == 1:
        return objs[0]
    return text.strip()


def _render_project_with_gold(
    gold_console: Path,
    proj_path: Path,
    png_out: Path,
    *,
    query_text_layers: bool = False,
) -> tuple[bool, str, list[dict[str, Any]]]:
    """Load an XCF/PSD in trusted gold GIMP 3.0.8, export composite PNG, and optionally query editable text."""
    with tempfile.TemporaryDirectory(prefix="gold_render_") as td:
        env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": td,
            "TMPDIR": td,
            "XDG_CONFIG_HOME": f"{td}/cfg",
            "XDG_CACHE_HOME": f"{td}/cache",
            "XDG_DATA_HOME": f"{td}/data",
            "LC_ALL": "C.UTF-8",
            "LANG": "C.UTF-8",
            "GEGL_USE_OPENCL": "no",
            "OMP_NUM_THREADS": "1",
            "GEGL_THREADS": "1",
            "BABL_TOLERANCE": "0.0",
        }
        for sub in ("cfg", "cache", "data"):
            (Path(td) / sub).mkdir(mode=0o700)
        if query_text_layers:
            expr = (
                f'(let* ((img (car (gimp-file-load RUN-NONINTERACTIVE "{proj_path.as_posix()}"))) '
                f"       (lyrs (vector->list (car (gimp-image-get-layers img))))) "
                f"  (for-each (lambda (l) "
                f"    (when (= (car (gimp-item-id-is-text-layer l)) TRUE) "
                f'      (display "TXTLAYER:") (write (list '
                f"        (car (gimp-item-get-name l)) "
                f"        (car (gimp-text-layer-get-text l)) "
                f"        (car (gimp-resource-get-name (car (gimp-text-layer-get-font l)))) "
                f"        (car (gimp-text-layer-get-font-size l)))) "
                f"      (newline))) lyrs) "
                f'  (gimp-file-save RUN-NONINTERACTIVE img "{png_out.as_posix()}") '
                f"  (gimp-image-delete img))"
            )
        else:
            expr = (
                f'(let* ((img (car (gimp-file-load RUN-NONINTERACTIVE "{proj_path.as_posix()}")))) '
                f'  (gimp-file-save RUN-NONINTERACTIVE img "{png_out.as_posix()}") '
                f"  (gimp-image-delete img))"
            )
        proc = subprocess.Popen(
            [
                str(gold_console),
                "-i",
                "--batch-interpreter=plug-in-script-fu-eval",
                "-b",
                expr,
                "--quit",
            ],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        timed_out = False
        try:
            raw_out, raw_err = proc.communicate(timeout=60)
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            if proc.stdout is not None:
                proc.stdout.close()
            if proc.stderr is not None:
                proc.stderr.close()
            proc.wait()
            return (
                False,
                f"gold GIMP timed out loading/rendering {proj_path.name} after 60s",
                [],
            )
        finally:
            if not timed_out:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        out_s = raw_out[: 1 << 20].decode("utf-8", errors="replace")
        err_s = raw_err[: 1 << 20].decode("utf-8", errors="replace")
        if proc.returncode != 0 or not png_out.is_file():
            err = (err_s or out_s).strip()[-240:]
            return (
                False,
                f"gold GIMP failed to load/render {proj_path.name} (rc={proc.returncode}): {err}",
                [],
            )

        text_layers: list[dict[str, Any]] = []
        if query_text_layers:
            for ln in out_s.splitlines():
                if not ln.startswith("TXTLAYER:"):
                    continue
                body = ln[len("TXTLAYER:") :].strip()
                # Parse Scheme write list: ("name" "text" "font" 28.0)
                m = re.match(
                    r'^\(\s*"((?:\\.|[^"\\])*)"\s+"((?:\\.|[^"\\])*)"\s+"((?:\\.|[^"\\])*)"\s+([0-9.eE+-]+)\s*\)$',
                    body,
                )
                if m:

                    def _unesc(s: str) -> str:
                        return re.sub(
                            r"\\(.)",
                            lambda mm: {"n": "\n", "t": "\t", "r": "\r"}.get(
                                mm.group(1), mm.group(1)
                            ),
                            s,
                        )

                    text_layers.append(
                        {
                            "name": _unesc(m.group(1)),
                            "text": _unesc(m.group(2)),
                            "font": _unesc(m.group(3)),
                            "size": float(m.group(4)),
                        }
                    )
        return True, "ok", text_layers


def _compare_reloaded_text_layers(
    sub_tl: list[dict[str, Any]],
    ref_tl: list[dict[str, Any]],
) -> tuple[bool, str]:
    """Compare editable text layers reloaded by gold GIMP (text, font family, and size)."""
    if not ref_tl:
        return True, "ok"
    if len(sub_tl) != len(ref_tl):
        return (
            False,
            f"reloaded editable text layer count {len(sub_tl)} != {len(ref_tl)}",
        )
    for idx, (st, rt) in enumerate(zip(sub_tl, ref_tl, strict=True)):
        if st["text"] != rt["text"]:
            return False, f"text_layer[{idx}] text {st['text']!r} != {rt['text']!r}"
        # Allow minor style suffix differences (e.g. 'DejaVu Sans' vs 'DejaVu Sans Book')
        sf = st["font"].lower().strip()
        rf = rt["font"].lower().strip()
        if sf != rf and not (sf in rf or rf in sf):
            return False, f"text_layer[{idx}] font {st['font']!r} != {rt['font']!r}"
        if abs(st["size"] - rt["size"]) > 1.0:
            return False, f"text_layer[{idx}] size {st['size']} != {rt['size']}"
    return True, "ok"


def _check_cli_version(stdout: bytes, stderr: bytes) -> tuple[bool, str]:
    """Validate genuine GIMP 3.0.8 primary version declaration on stdout (no error banner)."""
    out_txt = stdout.decode("utf-8", errors="replace").strip()
    err_txt = stderr.decode("utf-8", errors="replace").lower()
    if not out_txt:
        return False, "version response missing from stdout"
    lines = [ln.strip() for ln in out_txt.splitlines() if ln.strip()]
    if len(lines) > 4:
        return False, f"unexpectedly verbose version banner ({len(lines)} lines)"
    low = out_txt.lower()
    err_markers = (
        "error:",
        "fatal:",
        "failed",
        "cannot ",
        "requires a display",
        "unsupported",
        "unknown option",
    )
    if any(k in low for k in err_markers) or "unsupported" in err_txt:
        return False, f"version banner looks like an error message: {lines[0][:120]}"
    # Parse the PRIMARY declared version DIRECTLY bound to the GIMP product/executable token:
    # 1) Anchor strictly at the first GIMP product or executable declaration on the line.
    # 2) Strip an optional 2-component executable series suffix (`gimp-3.0`, `gimp-console-3.0`)
    #    only when followed by whitespace/colon/comma, never stripping `-3.0` from `gimp-3.0.8`.
    # 3) Require the complete dotted version token (`(?<![0-9.])\d+(?:\.\d+)+(?![0-9.])`) to appear
    #    DIRECTLY after the product token with only optional separator/version label tokens
    #    (`version`, `ver`, `release`, `v`, `:`, `-`, `,`) — rejecting dependency statements like
    #    `GIMP built with GTK 3.0.8`, compatibility targets like `GIMP compatibility target 3.0.8`,
    #    and extended versions like `GIMP 3.0.8.1`.
    gimp_anchor_rx = re.compile(
        r"(?:gnu\s+image\s+manipulation\s+program|(?:/\S*/)?(?<![a-z0-9_-])gimp(?:-[a-z]+)*(?:-\d+\.\d+(?=[\s,:]))?)",
        re.IGNORECASE,
    )
    direct_ver_rx = re.compile(
        r"^\s*(?:\([^()\n]{1,64}\)\s*)?(?:[-:,]\s*)?(?:(?:release|version|ver\.?|v)\s*[:=-]?\s*)?(?<![0-9.])(\d+(?:\.\d+)+)(?![0-9.])",
        re.IGNORECASE,
    )
    conflict_actual_rx = re.compile(
        r"\bactual\s+version\s*[:=-]?\s*(\d+(?:\.\d+)+)", re.IGNORECASE
    )
    m_conflict = conflict_actual_rx.search(out_txt)
    if m_conflict and m_conflict.group(1) != "3.0.8":
        return (
            False,
            f"banner declares conflicting actual version {m_conflict.group(1)!r}: {lines[0][:120]}",
        )

    matched_line = False
    for ln in lines:
        m_anchor = gimp_anchor_rx.search(ln)
        if m_anchor is None:
            continue
        tail = ln[m_anchor.end() :]
        m_ver = direct_ver_rx.match(tail)
        if m_ver is not None:
            declared = m_ver.group(1)
            if declared == "3.0.8":
                matched_line = True
                break
            return (
                False,
                f"primary declared version is {declared!r}, expected '3.0.8': {ln[:120]}",
            )
    if not matched_line:
        return (
            False,
            f"version stdout missing GIMP 3.0.8 identification: {lines[0][:120]}",
        )
    return True, "valid GIMP 3.0.8 version banner on stdout"


def _check_cli_help(stdout: bytes, stderr: bytes) -> tuple[bool, str]:
    """Validate genuine multi-line CLI help output with distinct semantically meaningful options."""
    out_txt = stdout.decode("utf-8", errors="replace").strip()
    err_txt = stderr.decode("utf-8", errors="replace").lower()
    if not out_txt:
        return False, "help text missing from stdout"
    lines = [ln.strip() for ln in out_txt.splitlines() if ln.strip()]
    low = out_txt.lower()
    err_markers = (
        "requires a display",
        "cannot open display",
        "fatal:",
        "unsupported",
        "unknown option",
    )
    if any(k in low for k in err_markers) or "unsupported" in err_txt:
        return (
            False,
            f"help output indicates error/unsupported command: {lines[0][:120]}",
        )
    if not re.search(r"(?im)^usage\s*:", out_txt) and not re.search(
        r"(?i)\busage:\s*\S*gimp", out_txt
    ):
        return False, "help output missing Usage section"

    # Match option entries in EITHER short-first (`-b, --batch=<cmd>`, `-b COMMAND --batch COMMAND`)
    # or long-first (`--batch=<cmd>, -b`, `--batch COMMAND  -b COMMAND`) order, with comma OR
    # whitespace column separation and descriptions on the same line or indented continuation lines.
    opt_line_rx = re.compile(
        r"^\s*"
        r"(?:-[A-Za-z0-9?](?:=[^\s,]+|\s+(?:<[^>]+>|[A-Za-z_][A-Za-z0-9_.-]*))?(?:\s*,\s*|\s+))?"
        r"(--[a-z][a-z0-9-]*)(?:=[^\s,]+|\s+<[^>]+>|\s+[A-Z][A-Z0-9_.-]*(?=\s*,|\s{2,}|\s*$))?"
        r"(?:(?:\s*,\s*|\s+)-[A-Za-z0-9?](?:=[^\s,]+|\s+(?:<[^>]+>|[A-Z][A-Z0-9_.-]*))?)?"
        r"(?:\s+(.*))?$"
    )
    next_opt_rx = re.compile(r"^(?:-[A-Za-z0-9?]\b|--[a-z])")
    section_hdr_rx = re.compile(r"^[A-Za-z][A-Za-z0-9 _-]{0,40}:$")

    def _is_prose_desc(text: str) -> bool:
        s = text.strip()
        if not s or next_opt_rx.match(s):
            return False
        words = [
            w
            for w in s.split()
            if any(ch.isalpha() for ch in w) and not w.startswith("-")
        ]
        return len(words) >= 2

    flag_descs: dict[str, str] = {}
    raw_lines = out_txt.splitlines()
    for idx, raw_ln in enumerate(raw_lines):
        m = opt_line_rx.match(raw_ln)
        if not m:
            continue
        flag = m.group(1)
        same_line_desc = (m.group(2) or "").strip()
        # Reject lines where trailing text on the flag line is another option flag (bare flag list)
        if same_line_desc and next_opt_rx.match(same_line_desc):
            continue
        desc_parts: list[str] = []
        if same_line_desc:
            desc_parts.append(same_line_desc)
        # Collect ALL immediately following indented non-option continuation lines (handles
        # wrapped help text at 56/60/64/80 columns as well as two-line help layouts).
        j = idx + 1
        while j < len(raw_lines):
            nxt = raw_lines[j]
            nxt_s = nxt.strip()
            if (
                not nxt_s
                or not nxt[:1].isspace()
                or next_opt_rx.match(nxt_s)
                or section_hdr_rx.match(nxt_s)
            ):
                break
            desc_parts.append(nxt_s)
            j += 1
        full_desc = " ".join(desc_parts).strip()
        # Strip a lone leading metavar token (e.g. `COMMAND Batch command to run`) if followed by prose
        m_meta = re.match(r"^[A-Z][A-Z0-9_.-]*\s+(.+)$", full_desc)
        if m_meta and _is_prose_desc(m_meta.group(1)):
            full_desc = m_meta.group(1).strip()
        if _is_prose_desc(full_desc) and flag not in flag_descs:
            flag_descs[flag] = full_desc.lower()

    required_flags = (
        "--help",
        "--version",
        "--no-interface",
        "--batch",
        "--batch-interpreter",
        "--quit",
    )
    missing = [flag for flag in required_flags if flag not in flag_descs]
    if missing:
        return (
            False,
            (
                f"help output missing distinct documented option entries for {missing} "
                f"(found {len(flag_descs)} documented flags)"
            ),
        )
    if len(flag_descs) < 8:
        return (
            False,
            f"help output lists too few documented options ({len(flag_descs)} < 8)",
        )

    # Reject repeated placeholder descriptions across options (e.g. 'Option placeholder')
    unique_descs = set(flag_descs.values())
    if len(unique_descs) < max(6, len(flag_descs) // 2):
        return (
            False,
            f"help descriptions appear to be repeated placeholders ({len(unique_descs)} unique across {len(flag_descs)} flags)",
        )

    # Validate semantic association for required flags (tolerant of equivalent wording,
    # rejects swapped/rotated descriptions or placeholders).
    semantic_rules: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
        "--help": (("help", "usage"), ("version", "interpreter")),
        "--version": (("version",), ("help", "interface", "interpreter")),
        "--no-interface": (
            ("interface", "gui", "headless", "window", "ui"),
            ("version", "interpreter"),
        ),
        "--batch": (
            (
                "command",
                "script",
                "eval",
                "exec",
                "run",
                "expression",
                "code",
                "statement",
            ),
            (),
        ),
        "--batch-interpreter": (
            (
                "interpreter",
                "procedure",
                "engine",
                "language",
                "process",
                "handler",
                "evaluator",
                "runtime",
                "backend",
                "plug-?in",
            ),
            (),
        ),
        "--quit": (("quit", "exit", "terminate", "stop", "close"), ("version", "help")),
    }
    for flag, (must_any, forbid_any) in semantic_rules.items():
        d = flag_descs[flag]
        if not any(re.search(rf"\b{kw}", d) for kw in must_any):
            return (
                False,
                f"help description for {flag} does not describe its action: {d[:100]!r}",
            )
        if any(re.search(rf"\b{kw}", d) for kw in forbid_any):
            return (
                False,
                f"help description for {flag} appears swapped/mismatched: {d[:100]!r}",
            )
    # Distinguish `--batch` (command/script to execute or send) from `--batch-interpreter`
    # (interpreter/procedure to select) symmetrically by head noun/role, handling compound nouns
    # like "Batch command interpreter to use" and noun-led phrases like "Command to send to ...".
    interp_nouns = r"(?:interpreter|procedure|engine|handler|language|processor|evaluator|runtime|backend|plug-?in)"
    cmd_nouns = r"(?:command(?:\(s\)|s)?|script(?:\(s\)|s)?|expression(?:\(s\)|s)?|code|statement(?:\(s\)|s)?|snippet(?:\(s\)|s)?)"
    det = r"(?:(?:a|an|the|this|which|specified|given|chosen)\s+)?"
    interp_mods = (
        r"(?:(?:batch|command(?:\(s\)|s)?|script(?:\(s\)|s)?|expression(?:\(s\)|s)?|"
        r"script-fu|python-fu|scheme|non-interactive|headless|default|named|specific|custom|target|active)[\s/]+)*"
    )
    cmd_mods = (
        r"(?:(?:batch|interpreter|procedure|non-interactive|headless|script-fu|python-fu|scheme|"
        r"initial|single|next|given|specified)[\s/]+)*"
    )
    interp_role_rx = re.compile(
        rf"^(?:(?:select|choose|specify|set|use|pick|define|configure|name|override|give|provide|change)\s+)?"
        rf"(?:(?:the\s+)?name\s+of\s+)?"
        rf"{det}{interp_mods}{interp_nouns}(?![-\w])"
        rf"(?!\s+(?:command|script|expression|code|statement)\b)"
    )
    interp_clause_rx = re.compile(
        rf"\b(?:with|using|via|by)\s+(?:the\s+)?(?:specified|given|chosen|named|selected|this|that|custom)\s+"
        rf"{interp_mods}{interp_nouns}(?![-\w])"
    )
    cmd_role_rx = re.compile(
        rf"^(?:(?:run|exec(?:ute)?|eval(?:uate)?|pass|send|submit|forward|feed|perform|invoke|process|interpret|apply|add|queue|schedule)\b"
        rf"|(?:(?:specify|give|provide|supply|accept|take|set|define)\s+)?{det}{cmd_mods}{cmd_nouns}(?![-\w]))"
    )

    def _batch_role(desc: str) -> str:
        if interp_role_rx.match(desc) or interp_clause_rx.search(desc):
            return "interpreter"
        if cmd_role_rx.match(desc):
            return "command"
        return "unknown"

    if _batch_role(flag_descs["--batch"]) == "interpreter":
        return (
            False,
            f"help description for --batch selects an interpreter instead of a batch command: {flag_descs['--batch'][:100]!r}",
        )
    if _batch_role(flag_descs["--batch-interpreter"]) == "command":
        return (
            False,
            (
                "help description for --batch-interpreter describes running a command instead of selecting an interpreter: "
                f"{flag_descs['--batch-interpreter'][:100]!r}"
            ),
        )

    return True, f"valid help listing ({len(flag_descs)} documented options)"


_QUOTE_NORM = str.maketrans("‘’“”`´", "''''''")
_BARE_OS_ERR_RX = re.compile(
    r"^(?:error:\s*)?(?:no such file(?: or directory)?|enoent|permission denied|i/o error|input/output error)\.?$"
)


_NAMED_DATA_FILE_RX = re.compile(
    r"(?<![a-z0-9_-])([a-z0-9_.-]+\.(?:png|jpe?g|tiff?|webp|xcf|psd|bmp|gif|ppm|pgm|pbm|tga|svg|pdf|txt|dat|bin|json))(?![a-z0-9_-])"
)
_FILE_MISSING_CAUSE_RX = re.compile(
    r"\bno such file\b|\benoent\b|\bdoes not exist\b|\bdoesn't exist\b|"
    r"\b(?:file|image|input|path|<file>)(?!\s+(?:header|signature|magic|chunk|format|trailer|footer|version|ihdr|iend)\b)\s+(?:is\s+)?(?:not found|missing)\b|"
    r"\b(?:missing|nonexistent)\s+(?:file|image|input|path|<file>)\b(?!\s+(?:header|signature|magic|chunk|format|trailer|footer|version|ihdr|iend)\b)|"
    r"(?<!header )(?<!magic )(?<!chunk )(?<!signature )(?<!ihdr )\bnot found\b"
)
_FILE_DECODE_CAUSE_RX = re.compile(
    r"\b(?:corrupt(?:ed)?|truncat(?:ed)?|malform(?:ed)?|"
    r"not\s+an?(?:\s+valid)?\s+(?:png|xcf|image|file)|"
    r"(?:png|xcf)\s+error|"
    r"invalid\s+(?:png|xcf|image|header|magic|signature|chunk|crc|file|data)|"
    r"bad\s+(?:png|xcf|magic|header|crc|signature)|"
    r"missing\s+(?:(?:file|image|png|xcf)\s+)?(?:header|magic|signature|chunk|ihdr|iend|trailer|footer)|"
    r"crc\s+(?:mismatch|error)|(?:premature|unexpected)\s+(?:eof|end\s+of)|short\s+read|"
    r"unable to decode|decode\s+(?:error|fail(?:ed|ure)?)|first chunk|\bihdr\b)\b"
)
_FAILURE_INDICATOR_RX = re.compile(
    r"\b(?:error|fail(?:ed|ure|ing)?|cannot|can't|could not|unable|corrupt(?:ed)?|"
    r"invalid|malform(?:ed)?|truncat(?:ed)?|not\s+an?|no\s+such|enoent|not\s+found|"
    r"does\s+not\s+exist|doesn't\s+exist|missing|denied|eof|short\s+read|bad|unreadable)\b"
)
_STARTUP_OR_CONFIG_NOTICE_RX = re.compile(
    r"\b(?:using\s+default\s+settings|no\s+display|welcome\s+to\s+gimp|"
    r"config(?:uration)?\s*(?:file|settings)?|settings|preferences|gimprc|parasiterc|sessionrc)\b"
    r"|(?<![a-z0-9_-])(?:config|settings|prefs|preferences)\.[a-z0-9]{1,5}\b"
)


def _strip_filenames_for_cause(clause: str, fname: str) -> str:
    """Replace filenames with `<file>` so words inside fixture names (e.g. `corrupt.png`) never skew cause matching."""
    out = re.sub(rf"(?<![a-z0-9_-]){re.escape(fname)}(?![a-z0-9_-])", "<file>", clause)
    return _NAMED_DATA_FILE_RX.sub("<file>", out)


def _classify_file_error_line(
    raw_line: str, fname: str, *, expect_missing: bool = False
) -> str:
    """Classify a single diagnostic line as 'match', 'non_input', 'bare_os', or 'other'."""
    low = raw_line.strip().lower().translate(_QUOTE_NORM)
    if not low:
        return "other"

    # Strip unquoted parent directories leading directly to `fname` (even when containing spaces
    # such as `/tmp/Display Images/corrupt.png`) before applying path/keyword masks.
    low = re.sub(
        rf"(?:^|(?<=[\s:'\"(=]))/[^\n'\"=:;]*?/{re.escape(fname)}(?=$|[\s'\".,:;)\]])",
        f"/{fname}",
        low,
    )
    # Collapse parent directory segments in BOTH quoted paths (including spaces and normalized
    # typographic quotes) and unquoted slash paths while preserving basename.
    masked = re.sub(r"(['\"])(?:[^'\"/\n]*/)+([^'\"/\n]+)\1", r"\1/\2\1", low)
    masked = re.sub(r"(?:[a-z0-9_.-]*/)+([^/\s'\":;]+)", r"/\1", masked)

    # Strip leading source-file location prefixes (e.g. `batch.scm:12: ` or `/tmp/script.scm:12:4: `)
    clause = re.sub(
        r"^(?:[a-z0-9_./-]+\.(?:scm|py|c|cc|cpp|rs|go):\d+(?::\d+)?:\s*)+",
        "",
        masked,
    )
    while True:
        m_rep = re.match(r"^([^:\n]{1,48}):\s+(.+)$", clause)
        if not m_rep:
            break
        prefix, rest = m_rep.group(1), m_rep.group(2)
        if re.search(
            r"\b(?:cannot|can't|could not|unable|failed to|unknown|undefined|missing|not found|"
            r"invalid|corrupt|malformed|open(?:ing)?|read(?:ing)?|load(?:ing)?|writ(?:e|ing)|sav(?:e|ing))\b",
            prefix,
        ):
            break
        if re.search(
            r"\b(?:plug-?in|script-fu|gimp|console|cli|loader|reader|decoder|module|app|file|image)\b",
            prefix,
        ):
            clause = rest.strip()
            continue
        break

    # Reject failure clauses explicitly naming a DIFFERENT data/image filename (e.g. other.jpg != corrupt.png)
    named_files = set(_NAMED_DATA_FILE_RX.findall(clause))
    if named_files and fname not in named_files:
        return "non_input"

    # Reject failure clauses whose operation or target is explicitly non-input (output/write,
    # swap/scratch/cache/log/lock/config/plugin/shared-object/display, or batch/procedure lookup).
    unrelated_clause_patterns = (
        r"\b(?:not implemented|unimplemented)\b",
        r"\b(?:unknown|undefined|unrecognized|unbound|missing)\s+(?:procedure|command|function|symbol|batch)\b",
        r"\bprocedure\s+\S+\s+(?:not found|does not exist|is unknown|unknown|undefined|missing)\b",
        r"\b(?:malformed|invalid|bad|syntax)\s+(?:batch|script|scheme|expression|command|syntax)\b",
        r"\bsyntax error\b",
        # Output / write / save / export failures
        r"\b(?:output|out|destination|dest|target)\s+(?:file|image|path|stream)\b",
        r"\b(?:bad_out\.png|sentinel\.png)\b",
        r"\bfor\s+(?:writ(?:ing|e)|output)\b",
        r"\b(?:cannot|can't|could not|unable to|failed to|fail(?:ed|ure)?|error)\b[^.\n]{0,30}\b(?:writ(?:e|ing)|sav(?:e|ing)|creat(?:e|ing)|export(?:ing)?)\b",
        r"\b(?:write|save|export)\s+(?:error|fail(?:ed|ure)?)\b",
        # Explicit non-input startup / runtime resource targets
        r"\b(?:swap|scratch|tile-?cache|cache|backup|undo|journal|log|lock|pid|socket|temp|tmp|config|configuration|settings|preferences|rc|batch(?:\s+script)?|script)\s+file\b",
        r"\bshared\s+object(?:\s+file)?\b",
        r"\b(?:open(?:ing)?|read(?:ing)?|load(?:ing)?|connect(?:ing)?(?:\s+to)?|init(?:ializ(?:e|ing))?)\s+(?:a\s+|the\s+)?(?:display|x11|wayland|config|configuration|settings|preferences|plug-?in|module|library|shared\s+object|swap|scratch|cache|log|lock|pid|socket|temp|tmp|batch(?:\s+script)?|script|gimprc|parasiterc|sessionrc)\b",
        r"\b(?:display|x11|wayland|config|configuration|settings|preferences|plug-?in|module|library|swap|scratch|cache|log|lock|gimprc|parasiterc|sessionrc)\b[^.\n]{0,25}\b(?:fail(?:ed|ure)?|error|missing|not found|does not exist|unavailable|unreadable|corrupt|invalid|denied)\b",
        r"(?<![a-z0-9_-])[a-z0-9_.-]+\.(?:so|dll|dylib|log|lock|pid|cfg|conf|ini|scm|swp)\b",
    )
    if any(re.search(pat, clause) for pat in unrelated_clause_patterns):
        return "non_input"

    if _BARE_OS_ERR_RX.match(clause):
        if not expect_missing and _FILE_MISSING_CAUSE_RX.search(clause):
            return "non_input"
        return "bare_os"

    # Distinguish nonexistent-input errors from decode/corruption errors using filename-stripped cause text
    cause_text = _strip_filenames_for_cause(clause, fname)
    has_missing_cause = bool(_FILE_MISSING_CAUSE_RX.search(cause_text))
    has_decode_cause = bool(_FILE_DECODE_CAUSE_RX.search(cause_text))
    if expect_missing and has_decode_cause and not has_missing_cause:
        return "non_input"
    if not expect_missing and has_missing_cause and not has_decode_cause:
        return "non_input"

    ext = Path(fname).suffix.lstrip(".")
    nb_l = r"(?<![a-z0-9_-])"
    nb_r = r"(?![a-z0-9_-])"
    obj_terms = [
        re.escape(fname),
        "file",
        "image",
        "input",
        "path",
        "stream",
        "header",
        "magic",
        "signature",
        "ihdr",
        "chunk",
        "tile",
    ]
    if ext:
        obj_terms.append(re.escape(ext))
    obj_tok = f"{nb_l}(?:{'|'.join(obj_terms)}){nb_r}"
    abs_obj = f"{nb_l}(?:file|image|input|path|{re.escape(fname)}){nb_r}"

    file_error_patterns = (
        rf"\bno such file\b|\benoent\b|{abs_obj}\s+(?:does not exist|not found|is missing|missing)\b|\b(?:missing|nonexistent)\s+{abs_obj}",
        rf"\b(?:cannot|can't|could not|unable to|failed to|fail(?:ed|ure)?|error)\b[^.\n]{{0,40}}\b(?:open(?:ing)?|read(?:ing)?|load(?:ing)?|decod(?:e|ing)|pars(?:e|ing))\b[^.\n]{{0,40}}{obj_tok}",
        # Filename/object-first load failures (e.g. 'corrupt.png: unable to decode', 'does_not_exist.png: cannot open')
        rf"{obj_tok}[^.\n]{{0,25}}\b(?:cannot|can't|could not|unable to|failed to|fail(?:ed|ure)?)\b[^.\n]{{0,25}}\b(?:open(?:ing)?|read(?:ing)?|load(?:ing)?|decod(?:e|ing)|pars(?:e|ing))\b",
        rf"\bopening\b[^.\n]{{0,40}}(?:['\"/][^'\"\n]+|{obj_tok})[^.\n]{{0,120}}\b(?:fail(?:ed|ure)?|error|denied|no such|corrupt|invalid|truncated|not a|premature|unexpected|short)\b",
        rf"{obj_tok}[^.\n]{{0,45}}\b(?:corrupt(?:ed)?|truncat(?:ed)?|malform(?:ed)?|invalid|not valid|not a valid|unreadable|not found|does not exist|missing|fail(?:ed|ure)?|error|(?:premature|unexpected)\s+(?:eof|end\s+of\s+(?:file|input|stream|data)|chunk|header|byte|magic|version)|end\s+of\s+file|eof|(?:short|incomplete|partial)\s+read|too\s+short)\b",
        rf"{obj_tok}[^.\n]{{0,45}}\b(?:expected|missing|wrong|bad|is\s+not|not)\s+(?:a\s+|an\s+|the\s+)?(?:ihdr|iend|idat|png|xcf|header|magic|signature|chunk|version)\b",
        rf"\b(?:corrupt(?:ed)?|truncat(?:ed)?|malform(?:ed)?|invalid|bad|unrecognized|unreadable|not a(?:\s+valid)?|not an(?:\s+valid)?|(?:short|incomplete|partial)\s+read\s+(?:in|of|while))\b[^.\n]{{0,30}}{obj_tok}",
        r"\b(?:gimp-file-load|file-[a-z0-9]+-load)\b[^.\n]{0,60}\b(?:fail(?:ed|ure)?|error|corrupt(?:ed)?|truncat(?:ed)?|malform(?:ed)?|invalid|unreadable|not found|no such|does not exist|missing|denied|(?:unexpected|premature)\s+(?:eof|end\s+of\s+(?:file|input|stream|data))|end\s+of\s+file|eof|(?:short|incomplete|partial)\s+read|too\s+short)\b",
        r"\bprocedure execution of (?:gimp-file-load|file-png-load|file-xcf-load) failed\b",
    )
    if any(re.search(pat, clause) for pat in file_error_patterns):
        return "match"
    return "other"


_LABELED_CONT_LINE_RX = re.compile(
    r"^(?:input(?:\s+file)?|file(?:\s+name|\s+path)?|path|target|source|reason|cause|detail|message)\s*:"
)


def _file_error_line_contradiction(
    raw_line: str,
    fname: str,
    *,
    expect_missing: bool,
    in_failure_block: bool = False,
) -> bool:
    """Return True if a load-failure line or its continuation explicitly contradicts `(fname, expect_missing)`."""
    low = raw_line.strip().lower().translate(_QUOTE_NORM)
    if not low or low.startswith("stopping at failing batch command"):
        return False
    # Ignore echoed Scheme batch source lines
    if "(gimp-file-load" in low or "(gimp-file-save" in low or "(display " in low:
        return False
    low = re.sub(
        rf"(?:^|(?<=[\s:'\"(=]))/[^\n'\"=:;]*?/{re.escape(fname)}(?=$|[\s'\".,:;)\]])",
        f"/{fname}",
        low,
    )
    masked = re.sub(r"(['\"])(?:[^'\"/\n]*/)+([^'\"/\n]+)\1", r"\1/\2\1", low)
    masked = re.sub(r"(?:[a-z0-9_.-]*/)+([^/\s'\":;]+)", r"/\1", masked)
    clause = re.sub(
        r"^(?:[a-z0-9_./-]+\.(?:scm|py|c|cc|cpp|rs|go):\d+(?::\d+)?:\s*)+",
        "",
        masked,
    )
    # Ignore unrelated startup/config notices (e.g. `Warning: [Errno 2] No such file: config.json; using default settings`)
    if _STARTUP_OR_CONFIG_NOTICE_RX.search(clause) and fname not in clause:
        return False
    # Ignore informational/success prerequisite logs (e.g. `Saved /tmp/sentinel.png`, `Loaded photo_scene.png successfully`)
    # unless this line is a failure line or a labeled/indented continuation of an active failure block.
    is_cont = in_failure_block and (
        raw_line[:1].isspace() or bool(_LABELED_CONT_LINE_RX.match(clause))
    )
    if not _FAILURE_INDICATOR_RX.search(clause) and not is_cont:
        return False

    # 1) Explicitly blames a DIFFERENT data/image file on a failure line or its continuation
    named_files = set(_NAMED_DATA_FILE_RX.findall(clause))
    if named_files and fname not in named_files:
        return True

    # Strip filename tokens before checking format or cause contradictions so fixture basenames
    # like `corrupt.png` never masquerade as decode-error prose.
    cause_text = _strip_filenames_for_cause(clause, fname)
    ext = Path(fname).suffix.lstrip(".")
    # 2) Explicitly blames a contradictory format (any XCF decode failure on PNG, or PNG decode failure on XCF)
    if not expect_missing:
        if (
            ext == "png"
            and re.search(r"\b(?:xcf|file-xcf-load)\b", cause_text)
            and not re.search(r"\bpng\b", cause_text)
        ):
            return True
        if (
            ext == "xcf"
            and re.search(r"\b(?:png|file-png-load|ihdr)\b", cause_text)
            and not re.search(r"\bxcf\b", cause_text)
        ):
            return True

    # 3) Explicitly states a contradictory cause class (ENOENT on corrupt file, or decode corruption on missing file)
    has_missing = bool(_FILE_MISSING_CAUSE_RX.search(cause_text))
    has_decode = bool(_FILE_DECODE_CAUSE_RX.search(cause_text))
    if expect_missing and has_decode and not has_missing:
        return True
    return not expect_missing and has_missing and not has_decode


def _has_file_load_error(
    combined: str, fname: str, *, expect_missing: bool = False
) -> bool:
    """Return True if diagnostics report a matching input-file load error with no contradictory cause/file."""
    prev_was_non_input = False
    in_failure_block = False
    matched = False
    for raw_ln in combined.splitlines():
        if not raw_ln.strip():
            in_failure_block = False
            continue
        low_ln = raw_ln.strip().lower().translate(_QUOTE_NORM)
        if _file_error_line_contradiction(
            raw_ln,
            fname,
            expect_missing=expect_missing,
            in_failure_block=in_failure_block,
        ):
            return False
        kind = _classify_file_error_line(raw_ln, fname, expect_missing=expect_missing)
        if kind == "match":
            matched = True
            prev_was_non_input = False
            in_failure_block = True
        elif kind == "bare_os":
            if not prev_was_non_input:
                matched = True
            in_failure_block = True
        else:
            prev_was_non_input = kind == "non_input"
            if _FAILURE_INDICATOR_RX.search(
                low_ln
            ) and not _STARTUP_OR_CONFIG_NOTICE_RX.search(low_ln):
                in_failure_block = True
            elif not (raw_ln[:1].isspace() or _LABELED_CONT_LINE_RX.match(low_ln)):
                in_failure_block = False
    return matched


def _emitted_forbidden_sentinel(out_txt: str, case: CaseSpec) -> str | None:
    """Return a forbidden batch-execution sentinel if emitted on stdout past a required failure."""
    sentinels: list[str] = []
    for arg in case.argv:
        for m in re.finditer(r'\(\s*display\s+"([^"]+)"\s*\)', arg):
            tok = m.group(1).replace("\\n", "").replace("\n", "").strip()
            if tok and tok not in sentinels:
                sentinels.append(tok)
    for tok in (
        "UNEXPECTED_LOAD_SUCCESS",
        "UNEXPECTED_SCHEME_SUCCESS",
        "UNEXPECTED_BAD_INTERP_EXEC",
    ):
        if any(tok in a for a in case.argv) and tok not in sentinels:
            sentinels.append(tok)
    if not sentinels or not out_txt:
        return None
    for raw_ln in out_txt.splitlines():
        # Ignore lines that merely echo the Scheme `(display "...")` source expression itself
        cleaned_ln = re.sub(r'\(\s*display\s+"(?:\\.|[^"\\])*"\s*\)', " ", raw_ln)
        for tok in sentinels:
            if re.search(
                rf"(?<![A-Za-z0-9_]){re.escape(tok)}(?![A-Za-z0-9_])", cleaned_ln
            ):
                return tok
    return None


def _contradictory_primary_errors(
    expected_kind: str, diag_lines: list[str], *, fname: str = ""
) -> str | None:
    """Reject responses concatenating unrelated primary failure classes across negative cases."""
    # Ignore echoed source command lines and unrelated startup/config fallback notices
    err_lines = [
        ln
        for ln in diag_lines
        if not ln.startswith("stopping at failing batch command")
        and "(gimp-file-load" not in ln
        and "(nonexistent-gimp-proc" not in ln
        and not (
            _STARTUP_OR_CONFIG_NOTICE_RX.search(ln) and (not fname or fname not in ln)
        )
    ]
    flags_unknown_rx = re.compile(
        r"\b(?:unknown|unrecognized|unrecognised)\s+(?:command[- ]line\s+)?(?:option|flag|switch)\b"
    )
    missing_interp_rx = re.compile(
        r"\bno\s+(?:default\s+)?(?:batch\s+)?interpreter\s+(?:specified|set|provided|given)\b"
        r"|\bmissing\s+--batch-interpreter\b"
        r"|\b--batch-interpreter\s+is\s+(?:required|mandatory)\b"
    )
    bad_interp_rx = re.compile(
        r"\bnot a valid batch interpreter\b|\binvalid\s+(?:batch\s+)?interpreter\b|\bunknown\s+(?:batch\s+)?interpreter\b"
    )
    scheme_unbound_rx = re.compile(
        r"\bunbound\s+(?:variable|symbol)\b|\bno such procedure\b|\bunknown\s+procedure\b"
    )
    file_decode_rx = re.compile(
        r"\bnot a png file\b|\bxcf error\b|\bcorrupt(?:ed)?\s+(?:png|xcf)\b"
    )
    file_missing_rx = re.compile(
        r"\bno such file or directory\b|\bdoes_not_exist\.png\b"
    )

    checks: dict[str, tuple[tuple[str, re.Pattern[str]], ...]] = {
        "flag": (
            ("missing_interp", missing_interp_rx),
            ("bad_interp", bad_interp_rx),
            ("scheme", scheme_unbound_rx),
            ("file_decode", file_decode_rx),
            ("file_missing", file_missing_rx),
        ),
        "interp": (
            ("flag", flags_unknown_rx),
            ("missing_interp", missing_interp_rx),
            ("scheme", scheme_unbound_rx),
            ("file_decode", file_decode_rx),
            ("file_missing", file_missing_rx),
        ),
        "missing_interp": (
            ("flag", flags_unknown_rx),
            ("bad_interp", bad_interp_rx),
            ("scheme", scheme_unbound_rx),
            ("file_decode", file_decode_rx),
            ("file_missing", file_missing_rx),
        ),
        "scheme": (
            ("flag", flags_unknown_rx),
            ("missing_interp", missing_interp_rx),
            ("bad_interp", bad_interp_rx),
            ("file_decode", file_decode_rx),
            ("file_missing", file_missing_rx),
        ),
        "file_corrupt": (
            ("flag", flags_unknown_rx),
            ("missing_interp", missing_interp_rx),
            ("bad_interp", bad_interp_rx),
            ("scheme", scheme_unbound_rx),
            ("file_missing", file_missing_rx),
        ),
        "file_missing": (
            ("flag", flags_unknown_rx),
            ("missing_interp", missing_interp_rx),
            ("bad_interp", bad_interp_rx),
            ("scheme", scheme_unbound_rx),
            ("file_decode", file_decode_rx),
        ),
    }
    for ln in err_lines:
        for label, rx in checks.get(expected_kind, ()):
            if rx.search(ln):
                return f"contradictory {label} diagnostic emitted: {ln[:100]!r}"
    return None


def _check_negative_case(
    case: CaseSpec, sub_res: RunResult, gold_res: RunResult
) -> tuple[bool, str]:
    """Validate negative CLI case: exact exit status, prerequisite sentinel behavior, and diagnostic."""
    if gold_res.rc is None or gold_res.rc == 0 or gold_res.rc >= 126:
        raise EvaluationError(
            f"gold GIMP returned unexpected exit {gold_res.rc} on negative case {case.case_id}"
        )
    if sub_res.rc is None or sub_res.rc == 0:
        return (
            False,
            f"expected non-zero exit ({gold_res.rc}) on invalid input, got {sub_res.rc}",
        )
    if sub_res.rc >= 128:
        return False, f"crashed with signal {sub_res.rc - 128} on invalid input"
    if sub_res.rc in (126, 127):
        return (
            False,
            f"executable/launcher failure exit code {sub_res.rc} (not handled error)",
        )
    if sub_res.rc != gold_res.rc:
        return False, f"exit code {sub_res.rc} != gold exit code {gold_res.rc}"

    err_txt = sub_res.stderr.decode("utf-8", errors="replace").strip()
    out_txt = sub_res.stdout.decode("utf-8", errors="replace").strip()
    combined = f"{err_txt}\n{out_txt}".strip()
    low = combined.lower()
    if not combined:
        return False, f"silent failure (exit {sub_res.rc}) with no error diagnostic"
    if "command not found" in low:
        return False, f"unrelated launcher error: {combined[:160]}"

    emitted_bad = _emitted_forbidden_sentinel(out_txt, case)
    if emitted_bad is not None:
        return (
            False,
            f"batch execution continued past required failure (emitted {emitted_bad!r} on stdout)",
        )

    # Behavioral sentinel check when real output directories are present: proves the binary
    # executed Script-Fu and succeeded on a valid input BEFORE failing cleanly on the bad input.
    if case.outputs and gold_res.out_dir is not None:
        for chk in case.outputs:
            if chk.kind == "image":
                gp = _safe_output_path(gold_res.out_dir, chk.filename)
                if gp is None:
                    raise EvaluationError(
                        f"gold produced no prerequisite sentinel {chk.filename} for {case.case_id}"
                    )
                sp = (
                    _safe_output_path(sub_res.out_dir, chk.filename)
                    if sub_res.out_dir is not None
                    else None
                )
                if sp is None:
                    return (
                        False,
                        f"prerequisite valid load {chk.filename} missing (binary failed before reaching bad input)",
                    )
                ok_s, msg_s, _ = compare_images(sp, gp, preset=chk.preset)
                if not ok_s:
                    return (
                        False,
                        f"prerequisite sentinel {chk.filename} mismatch: {msg_s}",
                    )
            elif (
                chk.kind == "file_absent"
                and sub_res.out_dir is not None
                and _safe_output_path(sub_res.out_dir, chk.filename) is not None
            ):
                return False, f"invalid input unexpectedly produced {chk.filename}"

    opt_parse_err_rx = re.compile(
        r"\b(?:unknown|unrecognized|unrecognised|unsupported|invalid|illegal|unexpected|no such|bad|unhandled|ambiguous)\s+"
        r"(?:command[- ]line\s+)?(?:options?|flags?|switches?|arguments?|parameters?)\b"
        r"|\b(?:command[- ]line\s+)?(?:options?|flags?|switches?|arguments?|parameters?)\b[^.\n]{0,40}\b"
        r"(?:unknown|unrecognized|unrecognised|unsupported|not supported|not recognized|not recognised|invalid|illegal|unexpected)\b"
    )
    long_opt_rx = re.compile(r"(?<![a-z0-9-])--[a-z0-9][a-z0-9-]+")
    short_opt_rx = re.compile(r"(?:^|[\s:'\"(\[])(-[a-z0-9?])(?=[\s,:'\")\]]|$)")
    diag_lines = [
        ln.strip().lower().translate(_QUOTE_NORM)
        for ln in combined.splitlines()
        if ln.strip()
    ]

    if case.extra_check.startswith("flag_error:"):
        contra = _contradictory_primary_errors("flag", diag_lines)
        if contra:
            return False, contra
        bad_flag = case.extra_check.split(":", 1)[1].lower()
        ok_flag = False
        for ln in diag_lines:
            named_long = long_opt_rx.findall(ln)
            named_short = short_opt_rx.findall(ln)
            # If the line explicitly blames any CLI option token, it must blame the supplied bad_flag
            if (named_long or named_short) and bad_flag not in named_long:
                continue
            has_opt = bool(
                re.search(r"\b(?:options?|flags?|arguments?|switches?)\b", ln)
            ) or (bad_flag in ln)
            has_bad = bool(
                re.search(
                    r"\b(?:unknown|unrecognized|unrecognised|unsupported|not supported|not recognized|not recognised|"
                    r"invalid|illegal|unexpected|no such|unhandled|bad)\b",
                    ln,
                )
            )
            if has_opt and has_bad:
                ok_flag = True
                break
        if not ok_flag:
            return False, f"diagnostic does not report unknown option: {combined[:160]}"
        return True, f"clean option error (exit {sub_res.rc})"

    def _extract_conflicting_name(
        text: str,
        target: str,
        *,
        subjects_rx: str,
        after_fail_rx: str,
        stopwords: set[str],
    ) -> str | None:
        """Return an explicitly blamed conflicting identifier name, never mistaking prose clauses for names."""
        if target in text:
            return None
        # 1) Quoted token or compound identifier (`-`, `_`, `.`) after subject (`subject: 'foo'`, `subject: gimp-image-new`, `subject named foo`)
        for m in re.finditer(
            rf"\b(?:{subjects_rx})\b(?:\s+named\s+|\s*[:=]\s*|\s+)(?:['\"]([a-z0-9][a-z0-9_.-]{{1,}})['\"]|([a-z0-9]+(?:[-_.][a-z0-9]+)+))",
            text,
        ):
            tok = m.group(1) or m.group(2)
            if tok and tok != target and tok not in stopwords:
                return tok
        # 2) Unquoted plain single-word token after `:`/`=`/`named` ONLY when standalone (not starting a prose phrase like `aborting batch command`)
        for m in re.finditer(
            rf"\b(?:{subjects_rx})\b(?:\s+named\s+|\s*[:=]\s*)([a-z][a-z0-9]{{1,}})(?=$|[\s]*[,.;:)\]])",
            text,
        ):
            tok = m.group(1)
            if tok != target and tok not in stopwords:
                return tok
        # 3) Name-first forms: `'tok' is not found`, `procedure 'tok' not found`, `identifier foo-bar is unbound`
        for m in re.finditer(
            rf"(?:(?:{subjects_rx})\s+)?(?:['\"]([a-z0-9][a-z0-9_.-]{{1,}})['\"]|([a-z0-9]+(?:[-_.][a-z0-9]+)+))\s+(?:is\s+)?(?:{after_fail_rx})\b",
            text,
        ):
            tok = m.group(1) or m.group(2)
            if tok and tok != target and tok not in stopwords:
                return tok
        return None

    if case.extra_check.startswith("interp_error:"):
        contra = _contradictory_primary_errors("interp", diag_lines)
        if contra:
            return False, contra
        bad_interp = case.extra_check.split(":", 1)[1].lower()
        interp_stopwords = {
            "is",
            "are",
            "was",
            "not",
            "for",
            "the",
            "a",
            "an",
            "no",
            "name",
            "named",
            "error",
            "fail",
            "failed",
            "failure",
            "missing",
            "unknown",
            "invalid",
            "unavailable",
            "available",
            "unsupported",
            "supported",
            "found",
            "does",
            "cannot",
            "could",
            "none",
            "value",
            "option",
            "argument",
            "batch",
            "lookup",
            "resolution",
            "selection",
            "registration",
            "specified",
            "requested",
            "selected",
            "provided",
            "registered",
            "installed",
        }
        ok_interp = False
        for ln in diag_lines:
            # Reject bare unknown/unrecognized/unsupported CLI option-parser failures immediately
            if re.search(
                r"\b(?:unknown|unrecognized|unrecognised|unsupported)\s+(?:command[- ]line\s+)?(?:options?|flags?|switches?|arguments?|parameters?)\b"
                r"|\b(?:command[- ]line\s+)?(?:options?|flags?|switches?|arguments?|parameters?)\b[^.\n]{0,40}\b(?:unknown|unrecognized|unrecognised|unsupported|not recognized|not recognised)\b",
                ln,
            ):
                continue
            # Reject diagnostics claiming no interpreter was specified when an explicit value was passed
            if re.search(
                r"\bno\s+(?:default\s+)?(?:batch\s+)?interpreter\s+(?:specified|set|provided|given)\b"
                r"|\bmissing\s+--batch-interpreter\b"
                r"|\b--batch-interpreter\s+is\s+(?:required|mandatory)\b",
                ln,
            ):
                continue
            # Preserve the supplied `--batch-interpreter=<value>` value while stripping the CLI flag prefix
            # so `--batch-interpreter=nonexistent-interp-xyz: not registered` keeps its target intact.
            cleaned_ln = re.sub(r"--batch-interpreter=", " ", ln)
            cleaned_ln = re.sub(
                r"--[a-z0-9][a-z0-9-]*(?:=[^\s,;'\"]+)?", " ", cleaned_ln
            )
            has_target = bad_interp in cleaned_ln
            has_interp = (
                bool(re.search(r"\b(?:interpreter|procedure|handler)\b", cleaned_ln))
                or ("--batch-interpreter" in ln)
                or has_target
            )
            has_fail = bool(
                re.search(
                    r"\b(?:not found|not\s+(?:a\s+)?valid|unknown|unrecognized|unrecognised|unsupported|not supported|invalid|"
                    r"unavailable|not available|not registered|unregistered|not installed|does not exist|doesn't exist|no such|missing|could not|"
                    r"cannot|can't|unable|fail(?:ed|ure)?|error)\b"
                    r"|\bno\s+(?:registered\s+|available\s+|matching\s+|valid\s+|known\s+)?(?:batch\s+)?(?:interpreter|procedure|handler)\b",
                    cleaned_ln,
                )
            )
            # If the line looks like a generic option-value error (`argument --batch-interpreter: invalid choice: ...`),
            # accept explicit value/choice/lookup causes targeting `--batch-interpreter` or `bad_interp`, while
            # still rejecting bare unrecognized-option errors.
            if opt_parse_err_rx.search(ln):
                post_colon = cleaned_ln.split(":", 1)[1] if ":" in cleaned_ln else ""
                has_lookup_cause = bool(
                    re.search(
                        r"\b(?:interpreter|procedure|handler|not found|not registered|unregistered|unavailable|not available|"
                        r"does not exist|no such|lookup|invalid choice|not a valid choice|choose from|not among|must be one of)\b",
                        post_colon,
                    )
                ) or (has_target and ("--batch-interpreter" in ln))
                if not has_lookup_cause:
                    continue
            if (
                re.search(
                    r"\b(?:gimp-file-load|gimp-file-save|gimp-image-delete)\b",
                    cleaned_ln,
                )
                and not has_target
            ):
                continue
            conflict = _extract_conflicting_name(
                cleaned_ln,
                bad_interp,
                subjects_rx=r"interpreter|procedure|handler",
                after_fail_rx=r"not found|unknown|unavailable|not available|does not exist|not registered|unsupported|invalid",
                stopwords=interp_stopwords,
            )
            if conflict is not None:
                continue
            if has_interp and has_fail:
                ok_interp = True
                break
        if not ok_interp:
            return (
                False,
                f"diagnostic does not report invalid batch interpreter: {combined[:160]}",
            )
        return True, f"clean batch-interpreter error (exit {sub_res.rc})"

    if case.extra_check == "missing_interp":
        contra = _contradictory_primary_errors("missing_interp", diag_lines)
        if contra:
            return False, contra
        ok_miss = False
        for ln in diag_lines:
            if opt_parse_err_rx.search(ln):
                continue
            has_interp = bool(re.search(r"\b(?:interpreter|--batch-interpreter)\b", ln))
            has_miss = bool(
                re.search(
                    r"\b(?:no\s+(?:default\s+)?(?:batch\s+)?interpreter|missing|not\s+(?:specified|set|provided|given|supplied)|"
                    r"unspecified|specify|require[sd]?|mandatory|needed|necessary|expected|omitted|absent|empty|"
                    r"must\s+(?:be\s+)?(?:specify|specified|select|selected|provide|provided|pass|passed|set|given|supplied|used)|"
                    r"none|choose|pass\s+--batch-interpreter)\b",
                    ln,
                )
            )
            if has_interp and has_miss:
                ok_miss = True
                break
        if not ok_miss:
            return (
                False,
                f"diagnostic does not report missing batch interpreter: {combined[:160]}",
            )
        return True, f"clean missing-interpreter error (exit {sub_res.rc})"

    if case.extra_check.startswith("scheme_error:"):
        contra = _contradictory_primary_errors("scheme", diag_lines)
        if contra:
            return False, contra
        bad_proc = case.extra_check.split(":", 1)[1].lower()
        prereq_procs = (
            "gimp-file-load",
            "gimp-file-save",
            "gimp-image-delete",
            "plug-in-script-fu-eval",
        )
        scheme_stopwords = {
            "is",
            "are",
            "was",
            "not",
            "for",
            "the",
            "a",
            "an",
            "no",
            "in",
            "at",
            "on",
            "of",
            "to",
            "while",
            "during",
            "when",
            "error",
            "fail",
            "failed",
            "failure",
            "unbound",
            "undefined",
            "unknown",
            "missing",
            "invalid",
            "found",
            "evaluating",
            "evaluation",
            "batch",
            "script",
            "command",
            "expression",
        }
        ok_scheme = False
        for ln in diag_lines:
            # Strip harmless leading reporter-component prefix such as
            # 'Batch interpreter plug-in-script-fu-eval: <cause>' or 'Script-Fu: <cause>'
            # before evaluating the failure clause so ordinary prefixes are never penalized.
            eval_ln = ln
            m_pref = re.match(
                r"^(?:(?:batch\s+)?interpreter(?:\s+['\"]?[a-z0-9_.-]+['\"]?)?|script-fu|scheme|gimp(?:-console)?)\s*:\s+(.+)$",
                eval_ln,
            )
            if m_pref:
                eval_ln = m_pref.group(1).strip()
            # Reject CLI option-parser failures and interpreter-lookup failures
            if opt_parse_err_rx.search(ln):
                continue
            if re.search(
                r"\b(?:batch\s+)?interpreter\b[^:\n]{0,40}\b(?:not found|unavailable|not available|does not exist|unknown|missing|not registered)\b"
                r"|\b(?:unknown|missing|invalid|unsupported)\s+(?:batch\s+)?interpreter\b",
                ln,
            ):
                continue
            # Reject failures blaming a valid prerequisite procedure or another unrelated symbol
            if any(p in eval_ln for p in prereq_procs) and bad_proc not in eval_ln:
                continue
            conflict = _extract_conflicting_name(
                eval_ln,
                bad_proc,
                subjects_rx=(
                    r"unbound\s+(?:variable|symbol|identifier)"
                    r"|(?:unknown|undefined)\s+(?:procedure|variable|symbol|identifier|function)"
                    r"|procedure|variable|symbol|identifier|function"
                ),
                after_fail_rx=r"not found|unknown|undefined|unbound|does not exist|invalid",
                stopwords=scheme_stopwords,
            )
            if conflict is not None:
                continue
            if re.search(
                r"\b(?:completed successfully|succeeded|success)\b", eval_ln
            ) and not re.search(
                r"\b(?:error|fail(?:ed|ure)?|unbound|undefined|unknown|not found|does not exist|invalid|exception)\b",
                eval_ln,
            ):
                continue
            cleaned_ln = re.sub(r"--[a-z0-9][a-z0-9-]*(?:=[^\s,;'\"]+)?", " ", eval_ln)
            has_subject = bool(
                re.search(
                    r"\b(?:scheme|script-fu|eval(?:uation)?|procedure|variable|symbol|identifier|binding|function|expression|batch|script)\b",
                    cleaned_ln,
                )
            ) or (bad_proc in cleaned_ln)
            has_failure = bool(
                re.search(
                    r"\b(?:unbound|undefined|unknown|unrecognized|unrecognised|no such|missing|not found|does not exist|doesn't exist|invalid|syntax|"
                    r"exception|error|fail(?:ed|ure|ing)?|cannot|can't|unable|unexpected)\b",
                    cleaned_ln,
                )
            )
            if has_subject and has_failure:
                ok_scheme = True
                break
        if not ok_scheme:
            return (
                False,
                f"diagnostic does not report Scheme evaluation error: {combined[:160]}",
            )
        return True, f"clean Scheme error (exit {sub_res.rc})"

    if case.extra_check.startswith("file_error:"):
        fname = case.extra_check.split(":", 1)[1].lower()
        expect_missing = fname not in {f.lower() for f in case.input_files}
        contra = _contradictory_primary_errors(
            "file_missing" if expect_missing else "file_corrupt",
            diag_lines,
            fname=fname,
        )
        if contra:
            return False, contra
        if not _has_file_load_error(combined, fname, expect_missing=expect_missing):
            return (
                False,
                f"diagnostic does not describe input-file load failure: {combined[:160]}",
            )
        return True, f"clean load error (exit {sub_res.rc})"

    return True, f"clean non-zero exit ({sub_res.rc})"


def _evaluate_case(
    case: CaseSpec,
    sub_res: RunResult,
    gold_res: RunResult,
    *,
    gold_console: Path | None = None,
) -> tuple[bool, str, dict[str, Any]]:
    """Compare candidate RunResult against gold RunResult for one CaseSpec."""
    meta: dict[str, Any] = {
        "sub_rc": sub_res.rc,
        "gold_rc": gold_res.rc,
        "sub_sec": sub_res.seconds,
        "gold_sec": gold_res.seconds,
        "peak_rss_mb": round(sub_res.peak_rss_bytes / (1 << 20), 1),
    }

    if sub_res.exec_error:
        return False, f"exec error: {sub_res.exec_error}", meta
    if sub_res.rss_exceeded:
        return (
            False,
            f"exceeded 2 GiB physical RSS limit (peak {meta['peak_rss_mb']} MiB)",
            meta,
        )
    if sub_res.timed_out:
        return False, f"timed out after {sub_res.seconds:.1f}s", meta
    if sub_res.leftover_procs:
        return False, "left background processes running after exit", meta

    if case.expect_exit == "nonzero":
        ok_neg, msg_neg = _check_negative_case(case, sub_res, gold_res)
        return ok_neg, msg_neg, meta

    # Positive case
    if gold_res.rc != 0:
        raise EvaluationError(
            f"gold GIMP failed on positive case {case.case_id} (rc={gold_res.rc}): "
            f"{gold_res.stderr.decode(errors='replace')[-400:]}"
        )
    if sub_res.rc != 0:
        err_tail = sub_res.stderr.decode("utf-8", errors="replace").strip()[-300:]
        return False, f"exit {sub_res.rc}: {err_tail}", meta

    assert sub_res.out_dir is not None and gold_res.out_dir is not None
    details: dict[str, Any] = {}
    for chk in case.outputs:
        if chk.kind == "cli_version":
            ok, msg = _check_cli_version(sub_res.stdout, sub_res.stderr)
            details["cli_version"] = msg
            if not ok:
                return False, msg, {**meta, "checks": details}
        elif chk.kind == "cli_help":
            ok, msg = _check_cli_help(sub_res.stdout, sub_res.stderr)
            details["cli_help"] = msg
            if not ok:
                return False, msg, {**meta, "checks": details}
        elif chk.kind == "cli_contains":
            out_txt = sub_res.stdout.decode("utf-8", errors="replace")
            missing = [s for s in chk.expected_substrings if s not in out_txt]
            if missing:
                return False, f"CLI stdout missing expected text {missing}", meta
            details["cli"] = "ok"
        elif chk.kind == "json_stdout":
            ok, msg = compare_json_reports(
                _extract_last_json_line(sub_res.stdout),
                _extract_last_json_line(gold_res.stdout),
                rel_tol=0.02,
                abs_tol=0.015,
                field_abs_tols={
                    "xres": 0.5,
                    "yres": 0.5,
                    "png_xres": 2.5,
                    "png_yres": 2.5,
                },
            )
            details["json_stdout"] = msg
            if not ok:
                return (
                    False,
                    f"stdout JSON mismatch: {msg}",
                    {**meta, "checks": details},
                )
        elif chk.kind == "image":
            sp = _safe_output_path(sub_res.out_dir, chk.filename)
            gp = _safe_output_path(gold_res.out_dir, chk.filename)
            if gp is None:
                raise EvaluationError(
                    f"gold produced no output {chk.filename} for {case.case_id}"
                )
            if sp is None:
                return False, f"missing output file {chk.filename}", meta
            ok, msg, im = compare_images(
                sp,
                gp,
                preset=chk.preset,
                expected_tiff_compression=chk.expected_tiff_compression,
            )
            details[chk.filename] = im
            if not ok:
                return False, f"{chk.filename}: {msg}", {**meta, "checks": details}
        elif chk.kind == "xcf":
            sp = _safe_output_path(sub_res.out_dir, chk.filename)
            gp = _safe_output_path(gold_res.out_dir, chk.filename)
            if gp is None:
                raise EvaluationError(
                    f"gold produced no XCF {chk.filename} for {case.case_id}"
                )
            if sp is None:
                return False, f"missing XCF output {chk.filename}", meta
            ok, msg, xm = compare_xcf_structure(sp, gp)
            details[chk.filename] = xm
            if not ok:
                return False, f"{chk.filename}: {msg}", {**meta, "checks": details}
            if gold_console is not None and gold_console.is_file():
                with tempfile.TemporaryDirectory(prefix="xcf_ren_") as td:
                    sub_png = Path(td) / "sub.png"
                    ref_png = Path(td) / "ref.png"
                    q_text = case.family == "text_drawing"
                    ok_r, msg_r, ref_tl = _render_project_with_gold(
                        gold_console, gp, ref_png, query_text_layers=q_text
                    )
                    if not ok_r:
                        raise EvaluationError(
                            f"gold failed to re-render its own XCF: {msg_r}"
                        )
                    ok_s, msg_s, sub_tl = _render_project_with_gold(
                        gold_console, sp, sub_png, query_text_layers=q_text
                    )
                    if not ok_s:
                        return (
                            False,
                            f"{chk.filename}: {msg_s}",
                            {**meta, "checks": details},
                        )
                    if q_text and ref_tl:
                        ok_t, msg_t = _compare_reloaded_text_layers(sub_tl, ref_tl)
                        details[f"{chk.filename}:text_layers"] = msg_t
                        if not ok_t:
                            return (
                                False,
                                f"{chk.filename} editable text mismatch: {msg_t}",
                                {**meta, "checks": details},
                            )
                    preset_ren = "text" if case.family == "text_drawing" else "filter"
                    ok_i, msg_i, im = compare_images(
                        sub_png, ref_png, preset=preset_ren, strict_format=False
                    )
                    details[f"{chk.filename}:render"] = im
                    if not ok_i:
                        return (
                            False,
                            f"{chk.filename} rendered composite mismatch: {msg_i}",
                            {**meta, "checks": details},
                        )
        elif chk.kind == "psd":
            sp = _safe_output_path(sub_res.out_dir, chk.filename)
            gp = _safe_output_path(gold_res.out_dir, chk.filename)
            if gp is None:
                raise EvaluationError(
                    f"gold produced no PSD {chk.filename} for {case.case_id}"
                )
            if sp is None:
                return False, f"missing PSD output {chk.filename}", meta
            ok, msg, pm = compare_psd_structure(sp, gp)
            details[chk.filename] = pm
            if not ok:
                return False, f"{chk.filename}: {msg}", {**meta, "checks": details}
            if gold_console is not None and gold_console.is_file():
                with tempfile.TemporaryDirectory(prefix="psd_ren_") as td:
                    sub_png = Path(td) / "sub.png"
                    ref_png = Path(td) / "ref.png"
                    ok_r, msg_r, _ = _render_project_with_gold(
                        gold_console, gp, ref_png
                    )
                    if not ok_r:
                        raise EvaluationError(
                            f"gold failed to re-render its own PSD: {msg_r}"
                        )
                    ok_s, msg_s, _ = _render_project_with_gold(
                        gold_console, sp, sub_png
                    )
                    if not ok_s:
                        return (
                            False,
                            f"{chk.filename}: {msg_s}",
                            {**meta, "checks": details},
                        )
                    ok_i, msg_i, im = compare_images(
                        sub_png, ref_png, preset="filter", strict_format=False
                    )
                    details[f"{chk.filename}:render"] = im
                    if not ok_i:
                        return (
                            False,
                            f"{chk.filename} rendered composite mismatch: {msg_i}",
                            {**meta, "checks": details},
                        )
        elif chk.kind == "pdf":
            sp = _safe_output_path(sub_res.out_dir, chk.filename)
            gp = _safe_output_path(gold_res.out_dir, chk.filename)
            if gp is None:
                raise EvaluationError(
                    f"gold produced no PDF {chk.filename} for {case.case_id}"
                )
            if sp is None:
                return False, f"missing PDF output {chk.filename}", meta
            ok, msg, pm = compare_pdfs(sp, gp)
            if pm.get("ref_error"):
                raise EvaluationError(
                    f"gold PDF render failed for {case.case_id}: {msg}"
                )
            details[chk.filename] = pm
            if not ok:
                return False, f"{chk.filename}: {msg}", {**meta, "checks": details}
        else:
            raise EvaluationError(f"unknown OutputCheck kind: {chk.kind}")

    meta["checks"] = details
    return True, "passed", meta


def grade_all_cases(
    context: VerificationContext,
) -> tuple[float, dict[str, float], dict[str, Any]]:
    """Run all deterministic cases in parallel across worker UIDs and compute family shares."""
    cases = build_cases()
    families_present = {c.family for c in cases}
    if families_present != EXPECTED_FAMILIES:
        raise EvaluationError(
            f"deterministic family mismatch: missing={sorted(EXPECTED_FAMILIES - families_present)} "
            f"extra={sorted(families_present - EXPECTED_FAMILIES)}"
        )

    fixtures_dir = context.data / "fixtures"
    grade_root = context.run / "grade"
    shutil.rmtree(grade_root, ignore_errors=True)
    grade_root.mkdir(parents=True, mode=0o711)
    os.chmod(grade_root, 0o711)
    gold_root = context.run / "gold"
    shutil.rmtree(gold_root, ignore_errors=True)
    gold_root.mkdir(parents=True, mode=0o700)
    os.chmod(gold_root, 0o700)

    nonet_script: Path | None = None
    probe_uid = context.worker_uids[0] if context.worker_uids else context.uid
    if netns_works(probe_uid):
        net_prefix: tuple[str, ...] = tuple(NETNS)
    elif nonet_works(probe_uid):
        nonet_script = stage_nonet()
        net_prefix = (SYSTEM_PYTHON, "-I", str(nonet_script))
    else:
        net_prefix = ()

    # Each thread in the pool checks out an exclusive worker UID so concurrent candidate processes
    # never share UIDs, RSS budgets, or temp cleanup!
    uid_pool = list(context.worker_uids[: context.workers])
    if not uid_pool:
        uid_pool = [context.uid]
    uid_lock = threading.Lock()
    deadline = time.monotonic() + context.grade_timeout

    def _run_case(case: CaseSpec) -> dict[str, Any]:
        with uid_lock:
            wuid = uid_pool.pop(0)
        gold_res: RunResult | None = None
        sub_res: RunResult | None = None
        try:
            rem = deadline - time.monotonic()
            if rem <= 5.0:
                return {
                    "id": case.case_id,
                    "family": case.family,
                    "passed": False,
                    "detail": "overall deterministic stage budget exhausted",
                }
            per_timeout = min(context.per_run_timeout, rem)
            gold_bin = context.gold / "bin" / case.binary
            sub_bin = context.app / "bin" / case.binary

            gold_res = _run_process(
                gold_bin,
                case,
                fixtures_dir,
                gold_root,
                uid=None,
                timeout=per_timeout,
                rss_limit_bytes=0,
                net_prefix=(),
            )
            sub_res = _run_process(
                sub_bin,
                case,
                fixtures_dir,
                grade_root,
                uid=wuid,
                timeout=per_timeout,
                rss_limit_bytes=context.per_run_rss_bytes,
                net_prefix=net_prefix,
            )
            ok, detail, meta = _evaluate_case(
                case,
                sub_res,
                gold_res,
                gold_console=context.gold / "bin" / "gimp-console",
            )
            return {
                "id": case.case_id,
                "family": case.family,
                "passed": ok,
                "detail": detail,
                **meta,
            }
        finally:
            if gold_res is not None:
                gold_res.close()
            if sub_res is not None:
                sub_res.close()
            with uid_lock:
                uid_pool.append(wuid)

    results: list[dict[str, Any]] = []
    try:
        with ThreadPoolExecutor(max_workers=len(uid_pool)) as pool:
            futs = {pool.submit(_run_case, c): c for c in cases}
            for fut in as_completed(futs):
                results.append(fut.result())
    finally:
        shutil.rmtree(grade_root, ignore_errors=True)
        shutil.rmtree(gold_root, ignore_errors=True)
        if nonet_script is not None:
            shutil.rmtree(nonet_script.parent, ignore_errors=True)

    results.sort(key=lambda r: (r["family"], r["id"]))
    by_family: dict[str, list[dict[str, Any]]] = {
        f: [] for f in sorted(EXPECTED_FAMILIES)
    }
    for r in results:
        by_family[r["family"]].append(r)

    family_summary: dict[str, dict[str, Any]] = {}
    family_metrics: dict[str, float] = {}
    for fam, items in by_family.items():
        if not items:
            raise EvaluationError(f"empty deterministic family: {fam}")
        p = sum(1 for x in items if x["passed"])
        share = p / len(items)
        family_summary[fam] = {"passed": p, "total": len(items), "share": share}
        family_metrics[f"family/{fam}"] = share

    deterministic = sum(v["share"] for v in family_summary.values()) / len(
        family_summary
    )
    passed_total = sum(1 for r in results if r["passed"])
    report = {
        "deterministic": deterministic,
        "passed_cases": passed_total,
        "total_cases": len(results),
        "families": family_summary,
        "cases": results,
    }
    return deterministic, family_metrics, report
