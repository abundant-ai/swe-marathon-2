"""Deterministic verification of schematic PDF interactive features and metadata:
property popups, bidirectional hierarchical navigation links, and AUTHOR/SUBJECT metadata,
plus each corresponding `--exclude-pdf-*` CLI flag alongside page appearance."""

from __future__ import annotations

import functools
import json
import math
import os
import pwd
import re
import shutil
import signal
import stat
import subprocess
import tempfile
import time
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

import numpy as np

from .. import compare as C
from .. import models as M
from .. import recorded as R
from .. import render as REN
from ..contracts import CheckResult, EvaluationError, Test, VerificationContext

EXPECTED_PDF_STDOUT = "Plotted to 'schematic.pdf'.\nDone.\n"
EXPECTED_PDF_STDERR = ""

_FIXTURES_DIR = Path(__file__).resolve().parent.parent / "fixtures"
_PDF_REF_PAGE_FILES = (
    _FIXTURES_DIR / "pdf_semantics_page1.png",
    _FIXTURES_DIR / "pdf_semantics_page2.png",
)


@functools.lru_cache(maxsize=1)
def _load_pdf_reference_pages() -> tuple[np.ndarray, ...]:
    """Load the KiCad-rendered reference pages for the 2-sheet schematic PDF fixture."""
    pages: list[np.ndarray] = []
    for path in _PDF_REF_PAGE_FILES:
        try:
            pages.append(REN.load_png(path.read_bytes()))
        except Exception as exc:
            raise EvaluationError(
                f"schematic PDF reference fixture {path.name} unreadable: {exc}"
            ) from exc
    return tuple(pages)


AUTHOR_VALUE = "AdaLovelace"
SUBJECT_VALUE = "HierarchicalPdfTest"
OVERRIDE_AUTHOR_VALUE = "GraceHopper"
OVERRIDE_SUBJECT_VALUE = "OverrideMetadataTest"
ROOT_MPN_VALUE = "SN-K9-8842"
SUB_MPN_VALUE = "SN-K9-9901"
FOOTPRINT_VALUE = "Resistor_SMD:R_0603"
NEUTRAL_OUTPUT_NAME = "schematic.pdf"

PDF_SEMANTICS_FAMILY = "sch-pdf-semantics"
MAX_PDF_BYTES = 16 << 20
PER_RUN_TIMEOUT = 30.0
MIN_PAGE_WIDTH = 400
MIN_PAGE_HEIGHT = 250
MIN_PAGE_INK_PIXELS = 200
MAX_PAGE_INK_SHARE = 0.50
MAX_VARIANT_MAE = 5.0
MIN_PAGE_DIFF_PIXELS = 50

_ROOT_UUID = "11111111-1111-4111-8111-111111111111"
_SYM1_UUID = "22222222-2222-4222-8222-222222222222"
_SYM1_P1_UUID = "22222222-2222-4222-8222-222222222223"
_SYM1_P2_UUID = "22222222-2222-4222-8222-222222222224"
_WIRE1_UUID = "22222222-2222-4222-8222-222222222225"
_SHEET_UUID = "33333333-3333-4333-8333-333333333333"
_SHEET_PIN_UUID = "33333333-3333-4333-8333-333333333334"
_SUB_UUID = "44444444-4444-4444-8444-444444444444"
_HLABEL_UUID = "44444444-4444-4444-8444-444444444445"
_WIRE2_UUID = "44444444-4444-4444-8444-444444444446"
_SYM2_UUID = "55555555-5555-4555-8555-555555555555"
_SYM2_P1_UUID = "55555555-5555-4555-8555-555555555556"
_SYM2_P2_UUID = "55555555-5555-4555-8555-555555555557"

_LIB_R = """\
  (lib_symbols
    (symbol "Device:R"
      (pin_numbers (hide yes))
      (pin_names (offset 0))
      (in_bom yes)
      (on_board yes)
      (property "Reference" "R"
        (at 2.032 0 90)
        (effects (font (size 1.27 1.27)))
      )
      (property "Value" "R"
        (at 0 0 90)
        (effects (font (size 1.27 1.27)))
      )
      (property "Footprint" ""
        (at -1.778 0 90)
        (effects (font (size 1.27 1.27)) (hide yes))
      )
      (property "Datasheet" "~"
        (at 0 0 0)
        (effects (font (size 1.27 1.27)) (hide yes))
      )
      (symbol "R_0_1"
        (rectangle (start -1.016 -2.54) (end 1.016 2.54)
          (stroke (width 0.254) (type default))
          (fill (type none))
        )
      )
      (symbol "R_1_1"
        (pin passive line (at 0 3.81 270) (length 1.27)
          (name "~" (effects (font (size 1.27 1.27))))
          (number "1" (effects (font (size 1.27 1.27))))
        )
        (pin passive line (at 0 -3.81 90) (length 1.27)
          (name "~" (effects (font (size 1.27 1.27))))
          (number "2" (effects (font (size 1.27 1.27))))
        )
      )
    )
  )"""

_ROOT_SCH = f"""\
(kicad_sch
  (version 20231120)
  (generator "eeschema")
  (generator_version "9.0")
  (uuid "{_ROOT_UUID}")
  (paper "A4")
  (title_block
    (title "PDF Semantics Fixture")
    (date "2025-01-01")
    (rev "1.0")
    (company "Fixture Corp")
  )
{_LIB_R}
  (wire (pts (xy 60.96 55.88) (xy 101.6 55.88))
    (stroke (width 0) (type default))
    (uuid "{_WIRE1_UUID}")
  )
  (symbol (lib_id "Device:R") (at 60.96 59.69 0) (unit 1)
    (in_bom yes) (on_board yes)
    (uuid "{_SYM1_UUID}")
    (property "Reference" "R1"
      (at 63.5 58.42 0)
      (effects (font (size 1.27 1.27)) (justify left))
    )
    (property "Value" "10k"
      (at 63.5 60.96 0)
      (effects (font (size 1.27 1.27)) (justify left))
    )
    (property "Footprint" "{FOOTPRINT_VALUE}"
      (at 59.182 59.69 90)
      (effects (font (size 1.27 1.27)) (hide yes))
    )
    (property "Datasheet" "~"
      (at 60.96 59.69 0)
      (effects (font (size 1.27 1.27)) (hide yes))
    )
    (property "MPN" "{ROOT_MPN_VALUE}"
      (at 60.96 59.69 0)
      (effects (font (size 1.27 1.27)) (hide yes))
    )
    (pin "1" (uuid "{_SYM1_P1_UUID}"))
    (pin "2" (uuid "{_SYM1_P2_UUID}"))
    (instances
      (project "pdf_sem"
        (path "/{_ROOT_UUID}"
          (reference "R1")
          (unit 1)
        )
      )
    )
  )
  (sheet (at 101.6 50.8) (size 30.48 20.32)
    (stroke (width 0.1524) (type solid))
    (fill (color 0 0 0 0.0000))
    (uuid "{_SHEET_UUID}")
    (property "Sheetname" "SubSheet"
      (at 101.6 50.0884 0)
      (effects (font (size 1.27 1.27)) (justify left bottom))
    )
    (property "Sheetfile" "sub.kicad_sch"
      (at 101.6 71.7042 0)
      (effects (font (size 1.27 1.27)) (justify left top))
    )
    (pin "SIG_A" input
      (at 101.6 55.88 180)
      (effects (font (size 1.27 1.27)) (justify left))
      (uuid "{_SHEET_PIN_UUID}")
    )
    (instances
      (project "pdf_sem"
        (path "/{_ROOT_UUID}"
          (page "2")
        )
      )
    )
  )
  (sheet_instances
    (path "/"
      (page "1")
    )
  )
)
"""

_SUB_SCH = f"""\
(kicad_sch
  (version 20231120)
  (generator "eeschema")
  (generator_version "9.0")
  (uuid "{_SUB_UUID}")
  (paper "A4")
{_LIB_R}
  (hierarchical_label "SIG_A" (shape input) (at 50.8 55.88 180)
    (effects (font (size 1.27 1.27)) (justify right))
    (uuid "{_HLABEL_UUID}")
  )
  (wire (pts (xy 50.8 55.88) (xy 60.96 55.88))
    (stroke (width 0) (type default))
    (uuid "{_WIRE2_UUID}")
  )
  (symbol (lib_id "Device:R") (at 60.96 59.69 0) (unit 1)
    (in_bom yes) (on_board yes)
    (uuid "{_SYM2_UUID}")
    (property "Reference" "R2"
      (at 63.5 58.42 0)
      (effects (font (size 1.27 1.27)) (justify left))
    )
    (property "Value" "4.7k"
      (at 63.5 60.96 0)
      (effects (font (size 1.27 1.27)) (justify left))
    )
    (property "Footprint" "{FOOTPRINT_VALUE}"
      (at 59.182 59.69 90)
      (effects (font (size 1.27 1.27)) (hide yes))
    )
    (property "Datasheet" "~"
      (at 60.96 59.69 0)
      (effects (font (size 1.27 1.27)) (hide yes))
    )
    (property "MPN" "{SUB_MPN_VALUE}"
      (at 60.96 59.69 0)
      (effects (font (size 1.27 1.27)) (hide yes))
    )
    (pin "1" (uuid "{_SYM2_P1_UUID}"))
    (pin "2" (uuid "{_SYM2_P2_UUID}"))
    (instances
      (project "pdf_sem"
        (path "/{_ROOT_UUID}/{_SHEET_UUID}"
          (reference "R2")
          (unit 1)
        )
      )
    )
  )
)
"""

_PROJECT_JSON = json.dumps(
    {
        "meta": {"filename": "pdf_sem.kicad_pro", "version": 1},
        "text_variables": {
            "AUTHOR": AUTHOR_VALUE,
            "SUBJECT": SUBJECT_VALUE,
        },
    },
    indent=2,
)


@dataclass(frozen=True)
class PdfSemanticsCase:
    record: str
    out_rel: str
    extra_flags: tuple[str, ...]
    expect_popups: bool
    expect_links: bool
    expect_metadata: bool
    expected_author: str = AUTHOR_VALUE
    expected_subject: str = SUBJECT_VALUE


PDF_SEMANTICS_CASES: tuple[PdfSemanticsCase, ...] = (
    PdfSemanticsCase(
        record="pdf_semantics/default",
        out_rel=NEUTRAL_OUTPUT_NAME,
        extra_flags=(),
        expect_popups=True,
        expect_links=True,
        expect_metadata=True,
    ),
    PdfSemanticsCase(
        record="pdf_semantics/exclude_property_popups",
        out_rel=NEUTRAL_OUTPUT_NAME,
        extra_flags=("--exclude-pdf-property-popups",),
        expect_popups=False,
        expect_links=True,
        expect_metadata=True,
    ),
    PdfSemanticsCase(
        record="pdf_semantics/exclude_hierarchical_links",
        out_rel=NEUTRAL_OUTPUT_NAME,
        extra_flags=("--exclude-pdf-hierarchical-links",),
        expect_popups=True,
        expect_links=False,
        expect_metadata=True,
    ),
    PdfSemanticsCase(
        record="pdf_semantics/exclude_metadata",
        out_rel=NEUTRAL_OUTPUT_NAME,
        extra_flags=("--exclude-pdf-metadata",),
        expect_popups=True,
        expect_links=True,
        expect_metadata=False,
    ),
    PdfSemanticsCase(
        record="pdf_semantics/define_var_override",
        out_rel=NEUTRAL_OUTPUT_NAME,
        extra_flags=(
            "-D",
            f"AUTHOR={OVERRIDE_AUTHOR_VALUE}",
            "-D",
            f"SUBJECT={OVERRIDE_SUBJECT_VALUE}",
        ),
        expect_popups=True,
        expect_links=True,
        expect_metadata=True,
        expected_author=OVERRIDE_AUTHOR_VALUE,
        expected_subject=OVERRIDE_SUBJECT_VALUE,
    ),
)

PDF_SEMANTICS_TESTS: tuple[Test, ...] = tuple(
    Test(
        record=c.record,
        family=PDF_SEMANTICS_FAMILY,
        checks=("exit", "stdout", "stderr", "files", "pdf_semantics", "render"),
        seconds=1.0,
    )
    for c in PDF_SEMANTICS_CASES
)


@dataclass(frozen=True)
class PdfSemanticsInfo:
    page_count: int
    author: str
    subject: str
    page_links: frozenset[tuple[int, int]]
    link_annots: tuple[tuple[int, int, tuple[float, float, float, float] | None], ...]
    popup_annots: tuple[
        tuple[int, str, str, tuple[float, float, float, float] | None], ...
    ]


# Reference annotation hit-target boxes derived directly from KiCad 10.0.8's PDF export
# of this 2-sheet A4 landscape fixture, in normalized [0, 1] displayed PDF Y-up coordinates:
# (nx0, ny0, nx1, ny1).
_REF_P1_SUBSHEET_RECT = (0.34183, 0.65025, 0.44497, 0.76981)
_REF_P1_R1_RECT = (0.20140, 0.69582, 0.22616, 0.73573)
_REF_P2_SIG_A_RECT = (0.14856, 0.73006, 0.17207, 0.73777)
_REF_P2_R2_RECT = (0.20140, 0.69582, 0.22819, 0.73573)

_HIT_MIN_IOU = 0.25
_HIT_MIN_CONTAINMENT = 0.55
_HIT_MAX_AREA_RATIO = 6.0
_HIT_MAX_OVERSHOOT = 0.025


def _hit_target_matches(
    got: tuple[float, float, float, float] | None,
    ref: tuple[float, float, float, float],
) -> bool:
    """True if normalized displayed annotation rect `got` is tightly anchored to KiCad's
    reference element hit target `ref` (requiring real intersection, meaningful IoU or
    bounded containment, tight center proximity, and bounded margin overshoot)."""
    if got is None:
        return False
    gx0, gy0, gx1, gy1 = got
    rx0, ry0, rx1, ry1 = ref
    gw, gh = gx1 - gx0, gy1 - gy0
    rw, rh = rx1 - rx0, ry1 - ry0
    if gw <= 0.0 or gh <= 0.0 or rw <= 0.0 or rh <= 0.0:
        return False
    inter_w = min(gx1, rx1) - max(gx0, rx0)
    inter_h = min(gy1, ry1) - max(gy0, ry0)
    if inter_w <= 0.0 or inter_h <= 0.0:
        return False
    inter_area = inter_w * inter_h
    got_area = gw * gh
    ref_area = rw * rh
    union_area = got_area + ref_area - inter_area
    iou = inter_area / union_area
    min_area = min(got_area, ref_area)
    max_area = max(got_area, ref_area)
    containment = inter_area / min_area
    area_ratio = max_area / min_area
    if not (
        iou >= _HIT_MIN_IOU
        or (containment >= _HIT_MIN_CONTAINMENT and area_ratio <= _HIT_MAX_AREA_RATIO)
    ):
        return False
    gxc, gyc = 0.5 * (gx0 + gx1), 0.5 * (gy0 + gy1)
    rxc, ryc = 0.5 * (rx0 + rx1), 0.5 * (ry0 + ry1)
    if abs(gxc - rxc) > max(0.015, 0.5 * rw):
        return False
    if abs(gyc - ryc) > max(0.020, 0.5 * rh):
        return False
    return (
        gx0 >= rx0 - _HIT_MAX_OVERSHOOT
        and gx1 <= rx1 + _HIT_MAX_OVERSHOOT
        and gy0 >= ry0 - _HIT_MAX_OVERSHOOT
        and gy1 <= ry1 + _HIT_MAX_OVERSHOOT
    )


_XMP_AUTHOR_RE = re.compile(
    r"<(?:dc:creator|pdf:Author)\b[^>]*>(.*?)</(?:dc:creator|pdf:Author)>",
    re.DOTALL | re.IGNORECASE,
)
_XMP_SUBJECT_RE = re.compile(
    r"<(?:dc:description|pdf:Subject)\b[^>]*>(.*?)</(?:dc:description|pdf:Subject)>",
    re.DOTALL | re.IGNORECASE,
)
_XML_TAG_RE = re.compile(r"<[^>]+>")


def _decode_pdf_bytes(raw: bytes) -> str:
    if raw.startswith(b"\xfe\xff"):
        return raw[2:].decode("utf-16-be", errors="replace")
    if raw.startswith(b"\xff\xfe"):
        return raw[2:].decode("utf-16-le", errors="replace")
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8", errors="replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1", errors="replace")


def _pdf_resolve(val, objects: dict[tuple[int, int], object], max_hops: int = 16):
    seen: set[tuple[int, int]] = set()
    cur = val
    for _ in range(max_hops):
        if not isinstance(cur, M._PdfRef):
            return cur
        key = (cur.num, cur.gen)
        if key in seen or key not in objects:
            return None
        seen.add(key)
        cur = objects[key]
    return None


def _collect_pages(
    node_ref,
    objects: dict[tuple[int, int], object],
    out: list[tuple[tuple[int, int] | None, dict]],
    seen: set[tuple[int, int]],
    max_pages: int = 64,
) -> None:
    if len(out) > max_pages:
        return
    key: tuple[int, int] | None = None
    cur = node_ref
    if isinstance(cur, M._PdfRef):
        key = (cur.num, cur.gen)
        if key in seen:
            return
        seen.add(key)
        cur = objects.get(key)
    if not isinstance(cur, dict):
        return
    t = cur.get("/Type")
    if isinstance(t, M._PdfName) and t.value == "/Page":
        out.append((key, cur))
        return
    kids = _pdf_resolve(cur.get("/Kids"), objects)
    if isinstance(kids, list):
        for kid in kids:
            _collect_pages(kid, objects, out, seen, max_pages=max_pages)


def _collect_named_dests(
    root: dict, objects: dict[tuple[int, int], object]
) -> dict[str, object]:
    dests: dict[str, object] = {}
    raw_dests = _pdf_resolve(root.get("/Dests"), objects)
    if isinstance(raw_dests, dict):
        for k, v in raw_dests.items():
            dests[k.lstrip("/")] = v
            dests[k] = v

    names_dict = _pdf_resolve(root.get("/Names"), objects)
    if isinstance(names_dict, dict):
        dest_tree = _pdf_resolve(names_dict.get("/Dests"), objects)
        seen: set[int] = set()
        stack: list[object] = [dest_tree] if isinstance(dest_tree, dict) else []
        budget = 4096
        while stack and budget > 0:
            node = stack.pop()
            budget -= 1
            if not isinstance(node, dict) or id(node) in seen:
                continue
            seen.add(id(node))
            arr = _pdf_resolve(node.get("/Names"), objects)
            if isinstance(arr, list):
                for i in range(0, len(arr) - 1, 2):
                    nk = _pdf_resolve(arr[i], objects)
                    nv = arr[i + 1]
                    if isinstance(nk, bytes):
                        dests[_decode_pdf_bytes(nk)] = nv
                    elif isinstance(nk, M._PdfName):
                        dests[nk.value] = nv
                        dests[nk.value.lstrip("/")] = nv
            kids = _pdf_resolve(node.get("/Kids"), objects)
            if isinstance(kids, list):
                for kid in kids:
                    resolved = _pdf_resolve(kid, objects)
                    if isinstance(resolved, dict):
                        stack.append(resolved)
    return dests


_PDF_DEST_MIN_LEN = {
    "/Fit": 2,
    "/FitB": 2,
    "/FitH": 3,
    "/FitV": 3,
    "/FitBH": 3,
    "/FitBV": 3,
    "/XYZ": 5,
    "/FitR": 6,
}


def _valid_dest_params(
    mode: str, params: list, objects: dict[tuple[int, int], object]
) -> bool:
    for p in params:
        rp = _pdf_resolve(p, objects)
        if rp is None:
            if mode == "/FitR":
                return False
            continue
        if isinstance(rp, bool) or not isinstance(rp, (int, float, Decimal)):
            return False
    return True


def _resolve_dest_page(
    dest,
    objects: dict[tuple[int, int], object],
    page_index: dict[tuple[int, int], int],
    page_count: int,
    named_dests: dict[str, object],
    depth: int = 0,
) -> int | None:
    if depth > 8 or dest is None:
        return None
    if isinstance(dest, M._PdfRef):
        dest = _pdf_resolve(dest, objects)
    if isinstance(dest, bytes):
        name = _decode_pdf_bytes(dest)
        return _resolve_dest_page(
            named_dests.get(name),
            objects,
            page_index,
            page_count,
            named_dests,
            depth + 1,
        )
    if isinstance(dest, M._PdfName):
        target = named_dests.get(dest.value)
        if target is None:
            target = named_dests.get(dest.value.lstrip("/"))
        return _resolve_dest_page(
            target, objects, page_index, page_count, named_dests, depth + 1
        )
    if isinstance(dest, dict):
        return _resolve_dest_page(
            dest.get("/D"), objects, page_index, page_count, named_dests, depth + 1
        )
    if isinstance(dest, list) and len(dest) >= 2:
        mode_obj = _pdf_resolve(dest[1], objects)
        if not isinstance(mode_obj, M._PdfName):
            return None
        min_len = _PDF_DEST_MIN_LEN.get(mode_obj.value)
        if min_len is None or len(dest) < min_len:
            return None
        if not _valid_dest_params(mode_obj.value, dest[2:min_len], objects):
            return None
        first = dest[0]
        if isinstance(first, M._PdfRef):
            return page_index.get((first.num, first.gen))
        if (
            isinstance(first, int)
            and not isinstance(first, bool)
            and 0 <= first < page_count
        ):
            return first
    return None


def _pdf_num(val, objects: dict[tuple[int, int], object]) -> float | None:
    resolved = _pdf_resolve(val, objects)
    if isinstance(resolved, bool):
        return None
    if isinstance(resolved, (int, float, Decimal)):
        f = float(resolved)
        return f if math.isfinite(f) and abs(f) < 1e9 else None
    return None


def _pdf_rect(
    val, objects: dict[tuple[int, int], object]
) -> tuple[float, float, float, float] | None:
    arr = _pdf_resolve(val, objects)
    if not isinstance(arr, list) or len(arr) != 4:
        return None
    nums = [_pdf_num(x, objects) for x in arr]
    if any(n is None for n in nums):
        return None
    x0, y0, x1, y1 = nums  # type: ignore[misc]
    return min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)


def _page_display_transform(
    pdict: dict, objects: dict[tuple[int, int], object]
) -> tuple[tuple[float, float, float, float] | None, int]:
    """Return `(visible_box, rotate_deg)` for a PDF page, inheriting `/MediaBox`,
    `/CropBox`, and `/Rotate` from ancestor `/Pages` nodes per ISO 32000-1 §7.7.3.4."""
    mediabox: tuple[float, float, float, float] | None = None
    cropbox: tuple[float, float, float, float] | None = None
    rotate: int | None = None
    cur: dict | None = pdict
    seen: set[int] = set()
    for _ in range(16):
        if cur is None or id(cur) in seen:
            break
        seen.add(id(cur))
        if mediabox is None:
            mediabox = _pdf_rect(cur.get("/MediaBox"), objects)
        if cropbox is None:
            cropbox = _pdf_rect(cur.get("/CropBox"), objects)
        if rotate is None:
            rval = _pdf_resolve(cur.get("/Rotate"), objects)
            if isinstance(rval, int) and not isinstance(rval, bool):
                rotate = rval % 360
        if mediabox is not None and cropbox is not None and rotate is not None:
            break
        parent = _pdf_resolve(cur.get("/Parent"), objects)
        cur = parent if isinstance(parent, dict) else None
    visible = mediabox
    if mediabox is not None and cropbox is not None:
        ix0 = max(mediabox[0], cropbox[0])
        iy0 = max(mediabox[1], cropbox[1])
        ix1 = min(mediabox[2], cropbox[2])
        iy1 = min(mediabox[3], cropbox[3])
        if ix1 > ix0 and iy1 > iy0:
            visible = (ix0, iy0, ix1, iy1)
    rot = rotate if rotate in (0, 90, 180, 270) else 0
    return visible, rot


def _clickable_norm_rect(
    adict: dict,
    display_box: tuple[float, float, float, float] | None,
    objects: dict[tuple[int, int], object],
    rotate: int = 0,
) -> tuple[bool, tuple[float, float, float, float] | None]:
    """Validate that `adict` has a visible, positive-area `/Rect` intersecting the page's
    visible display box (and not a full-page catch-all overlay), returning `(ok, norm_rect)`
    in normalized `[0, 1]` displayed Y-up page coordinates after applying `/CropBox` and
    `/Rotate`."""
    flags = _pdf_resolve(adict.get("/F"), objects)
    if (
        isinstance(flags, int)
        and not isinstance(flags, bool)
        and (flags & (1 | 2 | 32))
    ):
        return False, None
    rect = _pdf_rect(adict.get("/Rect"), objects)
    if rect is None:
        return False, None
    x0, y0, x1, y1 = rect
    w, h = x1 - x0, y1 - y0
    if w <= 0.0 or h <= 0.0:
        return False, None
    if display_box is not None:
        mx0, my0, mx1, my1 = display_box
        mw, mh = mx1 - mx0, my1 - my0
        if mw <= 0.0 or mh <= 0.0:
            return False, None
        if x1 <= mx0 or x0 >= mx1 or y1 <= my0 or y0 >= my1:
            return False, None
        if (w * h) >= 0.5 * (mw * mh):
            return False, None
        u0, u1 = (x0 - mx0) / mw, (x1 - mx0) / mw
        v0, v1 = (y0 - my0) / mh, (y1 - my0) / mh
        if rotate == 90:
            nx0, ny0, nx1, ny1 = v0, 1.0 - u1, v1, 1.0 - u0
        elif rotate == 180:
            nx0, ny0, nx1, ny1 = 1.0 - u1, 1.0 - v1, 1.0 - u0, 1.0 - v0
        elif rotate == 270:
            nx0, ny0, nx1, ny1 = 1.0 - v1, u0, 1.0 - v0, u1
        else:
            nx0, ny0, nx1, ny1 = u0, v0, u1, v1
        return True, (min(nx0, nx1), min(ny0, ny1), max(nx0, nx1), max(ny0, ny1))
    return True, None


_POPUP_CONTENT_KEYS = ("/Contents", "/RC", "/Popup")
_WIDGET_DISPLAY_KEYS = ("/Contents", "/TU", "/Popup")
_AA_EVENT_KEYS = ("/U", "/D", "/E", "/X", "/Fo", "/Bl")
_JS_DISPLAY_FUNCS = frozenset({"popupmenu", "popupmenuex", "alert", "execdialog"})


def _collect_js_scripts(
    adict: dict,
    objects: dict[tuple[int, int], object],
    stream_budget: list[int],
) -> list[str]:
    """Collect executable JavaScript code strings from `/A` and supported `/AA` activation
    events (`/U`, `/D`, `/E`, `/X`, `/Fo`, `/Bl`), following `/Next` action chains."""
    scripts: list[str] = []
    queue: list[object] = []
    if "/A" in adict:
        queue.append(adict["/A"])
    aa = _pdf_resolve(adict.get("/AA"), objects)
    if isinstance(aa, dict):
        for ek in _AA_EVENT_KEYS:
            if ek in aa:
                queue.append(aa[ek])
    seen: set[int] = set()
    budget = 64
    while queue and budget > 0:
        budget -= 1
        act = _pdf_resolve(queue.pop(0), objects)
        if isinstance(act, list):
            queue.extend(act)
            continue
        if not isinstance(act, dict) or id(act) in seen:
            continue
        seen.add(id(act))
        s_obj = _pdf_resolve(act.get("/S"), objects)
        if isinstance(s_obj, M._PdfName) and s_obj.value == "/JavaScript":
            js_val = _pdf_resolve(act.get("/JS"), objects)
            if isinstance(js_val, bytes):
                scripts.append(_decode_pdf_bytes(js_val))
            elif isinstance(js_val, M._PdfStream) and stream_budget[0] > 0:
                decoded, _ = M._pdf_decode_stream(
                    js_val.info, js_val.data, objects, max_bytes=stream_budget[0]
                )
                stream_budget[0] -= len(decoded)
                scripts.append(_decode_pdf_bytes(decoded))
        if "/Next" in act:
            queue.append(act["/Next"])
    return scripts


_JS_SIMPLE_ESCAPES: dict[str, str] = {
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "b": "\b",
    "f": "\f",
    "v": "\v",
    "\\": "\\",
    "'": "'",
    '"': '"',
    "`": "`",
}
_HEX_DIGITS = frozenset("0123456789abcdefABCDEF")
_OCT_DIGITS = frozenset("01234567")


def _decode_js_string(script: str, start: int, quote: str) -> tuple[str, int]:
    """Decode a JavaScript string literal starting at `script[start] == quote`,
    properly handling standard escapes (`\\n`, `\\r`, `\\t`, `\\xHH`, `\\uHHHH`,
    `\\u{...}`, octal, and line continuations)."""
    n = len(script)
    i = start + 1
    out: list[str] = []
    while i < n and script[i] != quote:
        ch = script[i]
        if ch != "\\":
            out.append(ch)
            i += 1
            continue
        i += 1
        if i >= n:
            break
        esc = script[i]
        if esc == "\r":
            i += 2 if (i + 1 < n and script[i + 1] == "\n") else 1
            continue
        if esc in ("\n", "\u2028", "\u2029"):
            i += 1
            continue
        if esc in _JS_SIMPLE_ESCAPES:
            out.append(_JS_SIMPLE_ESCAPES[esc])
            i += 1
            continue
        if (
            esc == "x"
            and i + 2 < n
            and all(c in _HEX_DIGITS for c in script[i + 1 : i + 3])
        ):
            out.append(chr(int(script[i + 1 : i + 3], 16)))
            i += 3
            continue
        if esc == "u":
            if i + 1 < n and script[i + 1] == "{":
                end_brace = script.find("}", i + 2)
                if end_brace > i + 2 and all(
                    c in _HEX_DIGITS for c in script[i + 2 : end_brace]
                ):
                    cp = int(script[i + 2 : end_brace], 16)
                    if 0 <= cp <= 0x10FFFF:
                        out.append(chr(cp))
                        i = end_brace + 1
                        continue
            if i + 4 < n and all(c in _HEX_DIGITS for c in script[i + 1 : i + 5]):
                out.append(chr(int(script[i + 1 : i + 5], 16)))
                i += 5
                continue
        if esc in _OCT_DIGITS:
            end_oct = i + 1
            val = int(esc, 8)
            while end_oct < n and end_oct < i + 3 and script[end_oct] in _OCT_DIGITS:
                nxt = val * 8 + int(script[end_oct], 8)
                if nxt > 255:
                    break
                val = nxt
                end_oct += 1
            out.append(chr(val))
            i = end_oct
            continue
        out.append(esc)
        i += 1
    if i < n and script[i] == quote:
        i += 1
    return "".join(out), i


def _tokenize_js(script: str) -> list[tuple[str, str]]:
    """Strip JavaScript `//` and `/* ... */` comments (respecting string literals) and
    return a list of `("str", decoded_value)` and `("code", token)` units."""
    tokens: list[tuple[str, str]] = []
    n = len(script)
    i = 0
    code_buf: list[str] = []

    def _flush_code() -> None:
        if code_buf:
            tokens.append(("code", "".join(code_buf)))
            code_buf.clear()

    while i < n:
        c = script[i]
        if c == "/" and i + 1 < n and script[i + 1] == "/":
            _flush_code()
            nl = script.find("\n", i + 2)
            i = n if nl == -1 else nl + 1
            continue
        if c == "/" and i + 1 < n and script[i + 1] == "*":
            _flush_code()
            end = script.find("*/", i + 2)
            i = n if end == -1 else end + 2
            continue
        if c in ("'", '"', "`"):
            _flush_code()
            decoded, i = _decode_js_string(script, i, c)
            tokens.append(("str", decoded))
            continue
        code_buf.append(c)
        i += 1
    _flush_code()

    units: list[tuple[str, str]] = []
    for kind, val in tokens:
        if kind == "str":
            units.append(("str", val))
        else:
            for m in re.finditer(
                r"[A-Za-z_$][A-Za-z0-9_$]*|[(){}\[\],:.+]|[^\sA-Za-z0-9_$(){}\[\],:.+]+",
                val,
            ):
                units.append(("code", m.group(0)))
    return units


def _collect_doc_js_display_funcs(
    root: dict,
    objects: dict[tuple[int, int], object],
    stream_budget: list[int],
) -> frozenset[str]:
    """Inspect document-level `/Names /JavaScript` scripts and return the set of display
    function names (lowercase): built-in `_JS_DISPLAY_FUNCS` plus any document helper
    functions (such as KiCad 10's `ShM`) whose comment-free body invokes a display function
    directly or via `.apply`/`.call`."""
    scripts: list[str] = []
    names_dict = _pdf_resolve(root.get("/Names"), objects)
    if isinstance(names_dict, dict):
        js_tree = _pdf_resolve(names_dict.get("/JavaScript"), objects)
        seen: set[int] = set()
        stack: list[object] = [js_tree] if isinstance(js_tree, dict) else []
        budget = 4096
        while stack and budget > 0:
            node = stack.pop()
            budget -= 1
            if not isinstance(node, dict) or id(node) in seen:
                continue
            seen.add(id(node))
            arr = _pdf_resolve(node.get("/Names"), objects)
            if isinstance(arr, list):
                for i in range(0, len(arr) - 1, 2):
                    val = _pdf_resolve(arr[i + 1], objects)
                    if isinstance(val, dict):
                        js_val = _pdf_resolve(val.get("/JS"), objects)
                    else:
                        js_val = val
                    if isinstance(js_val, bytes):
                        scripts.append(_decode_pdf_bytes(js_val))
                    elif isinstance(js_val, M._PdfStream) and stream_budget[0] > 0:
                        decoded, _ = M._pdf_decode_stream(
                            js_val.info,
                            js_val.data,
                            objects,
                            max_bytes=stream_budget[0],
                        )
                        stream_budget[0] -= len(decoded)
                        scripts.append(_decode_pdf_bytes(decoded))
            kids = _pdf_resolve(node.get("/Kids"), objects)
            if isinstance(kids, list):
                for kid in kids:
                    resolved = _pdf_resolve(kid, objects)
                    if isinstance(resolved, dict):
                        stack.append(resolved)

    func_calls: dict[str, set[str]] = {}
    for sc in scripts:
        units = _tokenize_js(sc)
        u_len = len(units)
        idx = 0
        while idx < u_len:
            if (
                units[idx] == ("code", "function")
                and idx + 2 < u_len
                and units[idx + 1][0] == "code"
                and re.fullmatch(r"[A-Za-z_$][A-Za-z0-9_$]*", units[idx + 1][1])
                and units[idx + 2] == ("code", "(")
            ):
                fname = units[idx + 1][1].lower()
                j = idx + 3
                pdepth = 1
                while j < u_len and pdepth > 0:
                    if units[j] == ("code", "("):
                        pdepth += 1
                    elif units[j] == ("code", ")"):
                        pdepth -= 1
                    j += 1
                if pdepth == 0 and j < u_len and units[j] == ("code", "{"):
                    bdepth = 1
                    k = j + 1
                    called: set[str] = func_calls.setdefault(fname, set())
                    while k < u_len and bdepth > 0:
                        uk, uv = units[k]
                        if uk == "code" and uv == "{":
                            bdepth += 1
                        elif uk == "code" and uv == "}":
                            bdepth -= 1
                        elif (
                            uk == "code"
                            and re.fullmatch(r"[A-Za-z_$][A-Za-z0-9_$]*", uv)
                            and (
                                (k + 1 < u_len and units[k + 1] == ("code", "("))
                                or (
                                    k + 3 < u_len
                                    and units[k + 1] == ("code", ".")
                                    and units[k + 2][0] == "code"
                                    and units[k + 2][1].lower() in ("apply", "call")
                                    and units[k + 3] == ("code", "(")
                                )
                            )
                        ):
                            called.add(uv.lower())
                        k += 1
                    idx = k
                    continue
            idx += 1

    display_funcs: set[str] = set(_JS_DISPLAY_FUNCS)
    changed = True
    while changed:
        changed = False
        for fname, called in func_calls.items():
            if fname not in display_funcs and (called & display_funcs):
                display_funcs.add(fname)
                changed = True
    return frozenset(display_funcs)


def _parse_js_expr(
    units: list[tuple[str, str]],
    pos: int,
    stop_tokens: frozenset[str],
    depth: int = 0,
) -> tuple[object, int]:
    """Parse one JavaScript argument/value expression into Python `str`, `list`, `dict`,
    or `None` (for opaque expressions), handling string `+` concatenation cleanly and
    guaranteeing strict forward progress on malformed input."""
    n = len(units)
    if pos >= n:
        return None, pos

    def _skip_to_stop(i: int) -> int:
        p = b = c = 0
        while i < n:
            uk, uv = units[i]
            if uk == "code":
                if p == 0 and b == 0 and c == 0 and uv in stop_tokens:
                    break
                if uv == "(":
                    p += 1
                elif uv == ")":
                    if p > 0:
                        p -= 1
                elif uv == "[":
                    b += 1
                elif uv == "]":
                    if b > 0:
                        b -= 1
                elif uv == "{":
                    c += 1
                elif uv == "}" and c > 0:
                    c -= 1
            i += 1
        return i

    if depth > 32:
        end = _skip_to_stop(pos)
        return None, max(end, pos + 1)

    def _parse_primary(i: int) -> tuple[object, int]:
        if i >= n:
            return None, i
        uk, uv = units[i]
        if uk == "str":
            return uv, i + 1
        if uk == "code" and uv == "[":
            i += 1
            arr: list[object] = []
            while i < n:
                if units[i] == ("code", "]"):
                    return arr, i + 1
                if units[i] == ("code", ","):
                    arr.append(None)
                    i += 1
                    continue
                prev = i
                val, i = _parse_js_expr(units, i, frozenset({",", "]"}), depth + 1)
                arr.append(val)
                if i < n and units[i] == ("code", ","):
                    i += 1
                elif i <= prev:
                    i = prev + 1
            return arr, i
        if uk == "code" and uv == "{":
            i += 1
            obj: dict[str, object] = {}
            while i < n:
                if units[i] == ("code", "}"):
                    return obj, i + 1
                if units[i] == ("code", ","):
                    i += 1
                    continue
                prev = i
                if i + 1 < n and units[i + 1] == ("code", ":"):
                    key = units[i][1]
                    val, i = _parse_js_expr(
                        units, i + 2, frozenset({",", "}"}), depth + 1
                    )
                    obj[key] = val
                else:
                    i = _skip_to_stop(i)
                if i < n and units[i] == ("code", ","):
                    i += 1
                elif i <= prev:
                    i = prev + 1
            return obj, i
        if uk == "code" and uv == "(":
            val, i = _parse_js_expr(units, i + 1, frozenset({")"}), depth + 1)
            if i < n and units[i] == ("code", ")"):
                i += 1
            return val, i
        end = _skip_to_stop(i)
        return None, end

    val, pos = _parse_primary(pos)
    while pos < n and units[pos] == ("code", "+"):
        prev = pos
        rhs, pos = _parse_primary(pos + 1)
        if isinstance(val, str) and isinstance(rhs, str):
            val = val + rhs
        else:
            val = None
        if pos <= prev:
            pos = prev + 1
    if pos < n and not (units[pos][0] == "code" and units[pos][1] in stop_tokens):
        pos = _skip_to_stop(pos)
    return val, pos


def _parse_js_call_args(
    units: list[tuple[str, str]], arg_start: int
) -> tuple[list[object], int] | None:
    """Parse balanced arguments starting right after `(` and return `(args, next_idx)`."""
    n = len(units)
    i = arg_start
    args: list[object] = []
    while i < n:
        if units[i] == ("code", ")"):
            return args, i + 1
        if units[i] == ("code", ","):
            args.append(None)
            i += 1
            continue
        prev = i
        val, i = _parse_js_expr(units, i, frozenset({",", ")"}), 0)
        args.append(val)
        if i < n and units[i] == ("code", ","):
            i += 1
        elif i <= prev:
            i = prev + 1
    return None


def _collect_menu_display_text(
    obj: object, out: list[str], *, allow_cmsg: bool = False
) -> None:
    """Extract ONLY displayed labels from `popUpMenuEx` / menu entry objects (`cName`,
    nested `oSubMenu`, and optionally `cMsg`), never `cReturn` or arbitrary keys."""
    if isinstance(obj, str):
        if obj.strip():
            out.append(obj.strip())
    elif isinstance(obj, dict):
        cname = obj.get("cName")
        if isinstance(cname, str) and cname.strip():
            out.append(cname.strip())
        if allow_cmsg:
            cmsg = obj.get("cMsg")
            if isinstance(cmsg, str) and cmsg.strip():
                out.append(cmsg.strip())
        sub = obj.get("oSubMenu")
        if isinstance(sub, list):
            for item in sub:
                _collect_menu_display_text(item, out, allow_cmsg=allow_cmsg)
    elif isinstance(obj, list):
        for item in obj:
            _collect_menu_display_text(item, out, allow_cmsg=allow_cmsg)


def _collect_popupmenu_text(obj: object, out: list[str]) -> None:
    """Extract displayed strings from `app.popUpMenu(...)` string / submenu array args."""
    if isinstance(obj, str):
        if obj.strip():
            out.append(obj.strip())
    elif isinstance(obj, list):
        for item in obj:
            _collect_popupmenu_text(item, out)


def _extract_call_display_strings(
    func_lower: str,
    inv_kind: str,
    args: list[object],
) -> list[str]:
    """Extract ONLY the user-visible displayed text from a parsed JS display call."""
    if inv_kind == "call":
        eff_args = args[1:]
    elif inv_kind == "apply":
        eff_args = args[1] if (len(args) >= 2 and isinstance(args[1], list)) else []
    else:
        eff_args = args

    out: list[str] = []
    if func_lower == "popupmenuex":
        for a in eff_args:
            _collect_menu_display_text(a, out)
    elif func_lower == "alert":
        if eff_args:
            first = eff_args[0]
            if isinstance(first, str) and first.strip():
                out.append(first.strip())
            elif isinstance(first, dict):
                cmsg = first.get("cMsg")
                if isinstance(cmsg, str) and cmsg.strip():
                    out.append(cmsg.strip())
    elif func_lower == "popupmenu":
        for a in eff_args:
            _collect_popupmenu_text(a, out)
    else:
        # Document-level display helper (e.g. KiCad 10's `ShM([["Reference = R1"], ...])`)
        # or `execDialog`. For 2D entry tables `[[label, opt_return], ...]`, take ONLY
        # index 0 (the visible label); for dicts take ONLY `cName`/`oSubMenu`/`cMsg`.
        for a in eff_args:
            if isinstance(a, str):
                if a.strip():
                    out.append(a.strip())
            elif isinstance(a, dict):
                _collect_menu_display_text(a, out, allow_cmsg=True)
            elif isinstance(a, list):
                non_none = [el for el in a if el is not None]
                if non_none and all(isinstance(el, list) for el in non_none):
                    for row in non_none:
                        if row:
                            _collect_menu_display_text(row[0], out, allow_cmsg=True)
                else:
                    _collect_menu_display_text(a, out, allow_cmsg=True)
    return out


def _extract_js_display_payload(
    script: str, display_funcs: frozenset[str] = _JS_DISPLAY_FUNCS
) -> str:
    """Strip JavaScript `//` and `/* ... */` comments (respecting string literals and JS
    escapes) and return ONLY the displayed string/menu-label payloads passed to a popup
    or display call (`popUpMenu`, `popUpMenuEx`, `alert`, `execDialog`, or a document-level
    wrapper calling one of them, including via `.apply`/`.call`). Return values (`cReturn`,
    2D-entry return columns) and unrelated object keys are ignored."""
    units = _tokenize_js(script)
    payloads: list[str] = []
    u_len = len(units)
    idx = 0
    while idx < u_len:
        kind, val = units[idx]
        arg_start = -1
        inv_kind = "direct"
        if kind == "code" and val.lower() in display_funcs:
            if idx + 1 < u_len and units[idx + 1] == ("code", "("):
                arg_start = idx + 2
            elif (
                idx + 3 < u_len
                and units[idx + 1] == ("code", ".")
                and units[idx + 2][0] == "code"
                and units[idx + 2][1].lower() in ("apply", "call")
                and units[idx + 3] == ("code", "(")
            ):
                inv_kind = units[idx + 2][1].lower()
                arg_start = idx + 4
        if arg_start >= 0:
            parsed = _parse_js_call_args(units, arg_start)
            if parsed is not None:
                args, next_idx = parsed
                arg_strs = _extract_call_display_strings(val.lower(), inv_kind, args)
                if arg_strs:
                    payloads.append("\n".join(arg_strs))
                idx = next_idx
                continue
        idx += 1
    return "\n".join(payloads)


def _extract_keys_text(
    root_val,
    allowed_keys: tuple[str, ...],
    objects: dict[tuple[int, int], object],
    stream_budget: list[int],
    *,
    include_ap_states: bool = False,
) -> str:
    parts: list[str] = []
    seen_refs: set[tuple[int, int]] = set()
    budget = [2048]

    def _walk(val, depth: int = 0) -> None:
        if depth > 12 or budget[0] <= 0 or val is None:
            return
        budget[0] -= 1
        if isinstance(val, M._PdfRef):
            key = (val.num, val.gen)
            if key in seen_refs:
                return
            seen_refs.add(key)
            target = objects.get(key)
            if isinstance(target, dict):
                tt = target.get("/Type")
                if isinstance(tt, M._PdfName) and tt.value in (
                    "/Page",
                    "/Pages",
                    "/Catalog",
                ):
                    return
            _walk(target, depth + 1)
            return
        if isinstance(val, bytes):
            txt = _decode_pdf_bytes(val).strip()
            if txt:
                parts.append(txt)
            return
        if isinstance(val, M._PdfStream):
            if stream_budget[0] <= 0:
                return
            decoded, _ = M._pdf_decode_stream(
                val.info, val.data, objects, max_bytes=stream_budget[0]
            )
            stream_budget[0] -= len(decoded)
            txt = _decode_pdf_bytes(decoded).strip()
            if txt:
                parts.append(txt)
            return
        if isinstance(val, list):
            for item in val:
                _walk(item, depth + 1)
            return
        if isinstance(val, dict):
            tt = val.get("/Type")
            if isinstance(tt, M._PdfName) and tt.value in (
                "/Page",
                "/Pages",
                "/Catalog",
            ):
                return
            for k in allowed_keys:
                if k in val:
                    _walk(val[k], depth + 1)
            if include_ap_states:
                parent = val.get("/Parent")
                if parent is not None:
                    p_obj = _pdf_resolve(parent, objects)
                    if isinstance(p_obj, dict) and any(
                        fk in p_obj for fk in ("/FT", "/TU")
                    ):
                        _walk(parent, depth + 1)

    _walk(root_val, 0)
    return "\n".join(parts)


def _extract_interactive_popup_text(
    adict: dict,
    subtype: str,
    objects: dict[tuple[int, int], object],
    stream_budget: list[int],
    display_funcs: frozenset[str] = _JS_DISPLAY_FUNCS,
) -> str | None:
    """Extract interactive property-popup content from a functioning PDF popup annotation.
    Rejects static `/FreeText`, `/NM`-only identifiers, and commented-out or unrelated JS."""
    if subtype == "/FreeText":
        return None
    if subtype in ("/Text", "/Popup") or "/Popup" in adict:
        txt = _extract_keys_text(adict, _POPUP_CONTENT_KEYS, objects, stream_budget)
        return txt if txt else None
    if subtype in ("/Link", "/Widget"):
        scripts = _collect_js_scripts(adict, objects, stream_budget)
        if scripts:
            js_payloads = [
                p
                for sc in scripts
                if (p := _extract_js_display_payload(sc, display_funcs))
            ]
            if js_payloads:
                return "\n".join(js_payloads)
    if subtype == "/Widget":
        txt = _extract_keys_text(
            adict,
            _WIDGET_DISPLAY_KEYS,
            objects,
            stream_budget,
            include_ap_states=True,
        )
        return txt if txt else None
    return None


def inspect_schematic_pdf(data: bytes) -> PdfSemanticsInfo:
    """Parse a schematic PDF structurally (independent of PDF serialization) and extract
    page count, Author/Subject metadata, internal hierarchical page links, and property
    popup annotations."""
    objects, trailer = M._parse_pdf(data)
    root = _pdf_resolve(trailer.get("/Root"), objects)
    if not isinstance(root, dict):
        raise M._PdfParseError("PDF has no /Root catalog")

    pages_node = root.get("/Pages")
    pages: list[tuple[tuple[int, int] | None, dict]] = []
    _collect_pages(pages_node, objects, pages, set())
    page_index: dict[tuple[int, int], int] = {
        key: idx for idx, (key, _) in enumerate(pages) if key is not None
    }
    named_dests = _collect_named_dests(root, objects)

    # 1. Extract Author / Subject from /Info, with XMP /Metadata fallback.
    author = ""
    subject = ""
    info = _pdf_resolve(trailer.get("/Info"), objects)
    if isinstance(info, dict):
        raw_a = _pdf_resolve(info.get("/Author"), objects)
        raw_s = _pdf_resolve(info.get("/Subject"), objects)
        if isinstance(raw_a, bytes):
            author = _decode_pdf_bytes(raw_a).strip()
        if isinstance(raw_s, bytes):
            subject = _decode_pdf_bytes(raw_s).strip()
    stream_budget = [M.MAX_DECOMPRESSED_BYTES]
    if not author or not subject:
        meta = _pdf_resolve(root.get("/Metadata"), objects)
        if isinstance(meta, M._PdfStream) and stream_budget[0] > 0:
            decoded, _ = M._pdf_decode_stream(
                meta.info, meta.data, objects, max_bytes=stream_budget[0]
            )
            stream_budget[0] -= len(decoded)
            xmp = _decode_pdf_bytes(decoded)
            if not author:
                ma = _XMP_AUTHOR_RE.search(xmp)
                if ma:
                    author = _XML_TAG_RE.sub(" ", ma.group(1)).strip()
            if not subject:
                ms = _XMP_SUBJECT_RE.search(xmp)
                if ms:
                    subject = _XML_TAG_RE.sub(" ", ms.group(1)).strip()

    # 2. Extract page-to-page hierarchical links and interactive popup annotations.
    display_funcs = _collect_doc_js_display_funcs(root, objects, stream_budget)
    page_links: set[tuple[int, int]] = set()
    link_annots: list[tuple[int, int, tuple[float, float, float, float] | None]] = []
    popup_annots: list[
        tuple[int, str, str, tuple[float, float, float, float] | None]
    ] = []
    for pidx, (_, pdict) in enumerate(pages):
        display_box, rotate = _page_display_transform(pdict, objects)
        annots = _pdf_resolve(pdict.get("/Annots"), objects)
        if not isinstance(annots, list):
            continue
        for a_item in annots:
            adict = _pdf_resolve(a_item, objects)
            if not isinstance(adict, dict):
                continue
            rect_ok, norm_rect = _clickable_norm_rect(
                adict, display_box, objects, rotate=rotate
            )
            if not rect_ok:
                continue
            st_obj = adict.get("/Subtype")
            subtype = st_obj.value if isinstance(st_obj, M._PdfName) else ""

            if subtype == "/Link":
                action = _pdf_resolve(adict.get("/A"), objects)
                action_type = ""
                if isinstance(action, dict):
                    s_obj = action.get("/S")
                    if isinstance(s_obj, M._PdfName):
                        action_type = s_obj.value

                is_direct_goto = False
                dest_obj = None
                if "/Dest" in adict:
                    is_direct_goto = True
                    dest_obj = adict["/Dest"]
                elif action_type == "/GoTo" and isinstance(action, dict):
                    is_direct_goto = True
                    dest_obj = action.get("/D")

                if is_direct_goto:
                    target = _resolve_dest_page(
                        dest_obj, objects, page_index, len(pages), named_dests
                    )
                    if target is not None and target != pidx:
                        page_links.add((pidx, target))
                        link_annots.append((pidx, target, norm_rect))
                    # Pure navigation link unless it also carries popup/JS text.
                    if not any(
                        k in adict for k in ("/Contents", "/Popup", "/AA")
                    ) and action_type in ("", "/GoTo"):
                        continue
                elif action_type == "/URI" and not any(
                    k in adict for k in ("/Contents", "/Popup", "/AA")
                ):
                    continue

            text = _extract_interactive_popup_text(
                adict, subtype, objects, stream_budget, display_funcs=display_funcs
            )
            if text is not None:
                popup_annots.append((pidx, subtype, text, norm_rect))

    return PdfSemanticsInfo(
        page_count=len(pages),
        author=author,
        subject=subject,
        page_links=frozenset(page_links),
        link_annots=tuple(link_annots),
        popup_annots=tuple(popup_annots),
    )


_REF_R1_PROPS = {
    "reference": "R1",
    "value": "10k",
    "footprint": FOOTPRINT_VALUE,
    "mpn": ROOT_MPN_VALUE,
}
_REF_R2_PROPS = {
    "reference": "R2",
    "value": "4.7k",
    "footprint": FOOTPRINT_VALUE,
    "mpn": SUB_MPN_VALUE,
}
_R1_FORBIDDEN_TOKENS = (SUB_MPN_VALUE, "R2", "4.7k")
_R2_FORBIDDEN_TOKENS = (ROOT_MPN_VALUE, "R1", "10k")
_SCH_PROPERTY_KEYS = frozenset(
    {
        "reference",
        "value",
        "footprint",
        "datasheet",
        "mpn",
        "sheetname",
        "sheetfile",
        "net",
        "resolved netclass",
    }
)
_PROPERTY_POPUP_MARKERS = (
    ROOT_MPN_VALUE,
    SUB_MPN_VALUE,
    FOOTPRINT_VALUE,
    "MPN",
    "Footprint",
    "Reference",
    "Sheetname",
    "Sheetfile",
)
_PROP_LINE_RE = re.compile(r"^\s*([A-Za-z][A-Za-z0-9 _-]{0,31})\s*[:=]\s*(.+?)\s*$")


def _parse_popup_properties(txt: str) -> dict[str, set[str]]:
    """Decode `Key = Value` or `Key: Value` property pairs from a popup annotation's text."""
    props: dict[str, set[str]] = {}
    for line in txt.splitlines():
        m = _PROP_LINE_RE.match(line)
        if not m:
            continue
        key = " ".join(m.group(1).strip().lower().split())
        val = m.group(2).strip()
        if key and val:
            props.setdefault(key, set()).add(val)
    return props


def _popup_matches_component(
    txt: str,
    expected_props: dict[str, str],
    forbidden_values: tuple[str, ...],
) -> bool:
    """True iff `txt` decodes to the exact expected `Key = Value` / `Key: Value` property
    pairs for the component (with a single exact value per required key and none of the
    other component's identifying values present)."""
    props = _parse_popup_properties(txt)
    for k, exp_v in expected_props.items():
        if props.get(k) != {exp_v}:
            return False
    all_vals = {v for vals in props.values() for v in vals}
    for bad in forbidden_values:
        if bad in all_vals or re.search(
            rf"(?<![A-Za-z0-9_.-]){re.escape(bad)}(?![A-Za-z0-9_.-])", txt
        ):
            return False
    return True


def _is_property_popup_annot(
    pidx: int, txt: str, rect: tuple[float, float, float, float] | None
) -> bool:
    """True if a popup annotation acts as a schematic property popup, by role/target
    anchoring on a fixture component OR by carrying schematic property key/value pairs or
    property markers (rejecting remaining value-only popups like `'Value: 10k'`)."""
    if pidx == 0 and _hit_target_matches(rect, _REF_P1_R1_RECT):
        return True
    if pidx == 1 and _hit_target_matches(rect, _REF_P2_R2_RECT):
        return True
    props = _parse_popup_properties(txt)
    if any(k in _SCH_PROPERTY_KEYS for k in props):
        return True
    return any(marker in txt for marker in _PROPERTY_POPUP_MARKERS)


def verify_pdf_semantics_info(
    info: PdfSemanticsInfo, case: PdfSemanticsCase
) -> str | None:
    """Return None if `info` satisfies all semantic expectations for `case`, else the
    first failure explanation."""
    if info.page_count != 2:
        return f"expected 2 PDF pages, got {info.page_count}"

    # 1. Document metadata (AUTHOR / SUBJECT variables): exact decoded field equality.
    exp_author = case.expected_author.strip()
    exp_subject = case.expected_subject.strip()
    got_author = info.author.strip()
    got_subject = info.subject.strip()
    if case.expect_metadata:
        if got_author != exp_author:
            return f"PDF Author metadata expected {exp_author!r}, got {got_author!r}"
        if got_subject != exp_subject:
            return f"PDF Subject metadata expected {exp_subject!r}, got {got_subject!r}"
    else:
        if got_author or got_subject:
            return (
                f"--exclude-pdf-metadata did not suppress Author/Subject metadata "
                f"(got Author={got_author!r}, Subject={got_subject!r})"
            )

    # 2. Bidirectional hierarchical navigation links (root <-> subsheet), tightly anchored to elements
    has_fwd = any(
        src == 0 and dst == 1 and _hit_target_matches(rect, _REF_P1_SUBSHEET_RECT)
        for src, dst, rect in info.link_annots
    )
    has_rev = any(
        src == 1 and dst == 0 and _hit_target_matches(rect, _REF_P2_SIG_A_RECT)
        for src, dst, rect in info.link_annots
    )
    any_cross_link = (0, 1) in info.page_links or (1, 0) in info.page_links
    if case.expect_links:
        if not (has_fwd and has_rev):
            return (
                f"expected hierarchical PDF links anchored at SubSheet (0->1) and "
                f"SIG_A (1->0), got {sorted(info.page_links)}"
            )
    else:
        if any_cross_link:
            return (
                f"--exclude-pdf-hierarchical-links did not suppress hierarchical "
                f"navigation links (got {sorted(info.page_links)})"
            )

    # 3. Interactive property popups on BOTH root sheet (R1) and subsheet (R2): exact
    #    component property pairs anchored at each symbol (rejecting swapped/combined/partial).
    root_has_r1_props = any(
        pidx == 0
        and _hit_target_matches(rect, _REF_P1_R1_RECT)
        and _popup_matches_component(txt, _REF_R1_PROPS, _R1_FORBIDDEN_TOKENS)
        for pidx, _, txt, rect in info.popup_annots
    )
    sub_has_r2_props = any(
        pidx == 1
        and _hit_target_matches(rect, _REF_P2_R2_RECT)
        and _popup_matches_component(txt, _REF_R2_PROPS, _R2_FORBIDDEN_TOKENS)
        for pidx, _, txt, rect in info.popup_annots
    )
    prop_popups = [
        (pidx, st, txt)
        for pidx, st, txt, rect in info.popup_annots
        if _is_property_popup_annot(pidx, txt, rect)
    ]
    if case.expect_popups:
        if not root_has_r1_props:
            return (
                f"expected symbol property popup anchored at R1 on page 1 with exact "
                f"Reference/Value/Footprint/MPN ({ROOT_MPN_VALUE!r}) "
                f"(found {len(info.popup_annots)} popup annotations)"
            )
        if not sub_has_r2_props:
            return (
                f"expected symbol property popup anchored at R2 on page 2 with exact "
                f"Reference/Value/Footprint/MPN ({SUB_MPN_VALUE!r}) "
                f"(found {len(info.popup_annots)} popup annotations)"
            )
    else:
        if prop_popups:
            return (
                f"--exclude-pdf-property-popups did not suppress property popups "
                f"(found {len(prop_popups)} property popup annotations)"
            )
    return None


def _write_fixture(root: Path) -> None:
    (root / "pdf_sem.kicad_pro").write_text(_PROJECT_JSON, encoding="utf-8")
    (root / "pdf_sem.kicad_sch").write_text(_ROOT_SCH, encoding="utf-8")
    (root / "sub.kicad_sch").write_text(_SUB_SCH, encoding="utf-8")


def _worker_name(uid: int | None) -> str:
    if uid is None:
        return "dev"
    try:
        return pwd.getpwuid(uid).pw_name
    except KeyError:
        return f"worker{uid}"


@dataclass(frozen=True)
class _ExportRun:
    rc: int | None
    timed_out: bool
    exec_err: str | None
    stdout: bytes
    stderr: bytes
    out_truncated: bool
    err_truncated: bool
    root: str
    home: str
    files_err: str | None
    pdf_bytes: bytes | None


# Real KiCad 10.0.8 creates this single project-local preferences sidecar next to
# `pdf_sem.kicad_pro` on schematic exports; clean-room implementations need not write it,
# while every other file (`.history/...`, `*.lck`, `fp-info-cache`, other `.kicad_prl`,
# etc.) is strictly rejected via complete unfiltered project snapshots.
_OPTIONAL_PROJECT_SIDECARS = frozenset({"pdf_sem.kicad_prl"})


def _check_project_tree_delta(
    before: dict[str, str],
    after: dict[str, str],
    expected_outputs: set[str] | frozenset[str],
    optional_outputs: set[str] | frozenset[str] = _OPTIONAL_PROJECT_SIDECARS,
) -> str | None:
    """Verify exact project file delta against complete unfiltered snapshots: only
    `expected_outputs` (plus optional demonstrated project sidecar `pdf_sem.kicad_prl`)
    written, no inputs modified or deleted, and no unexpected extra files created."""
    allowed_written = set(expected_outputs) | set(optional_outputs)
    written = {rel: h for rel, h in after.items() if before.get(rel) != h}
    removed = sorted(set(before) - set(after))
    problems = [
        f"{rel}: written, but not by KiCad"
        for rel in sorted(written)
        if rel not in allowed_written
    ]
    problems += [
        f"{rel}: missing" for rel in sorted(expected_outputs) if rel not in after
    ]
    if removed:
        problems.append(f"removed files: [] expected, got {removed[:3]}")
    return problems[0] if problems else None


def _check_export_streams(
    expected_stdout: str,
    expected_stderr: str,
    got_stdout: bytes,
    got_stderr: bytes,
    out_truncated: bool,
    err_truncated: bool,
    run_root: str,
    run_home: str,
    argv: list[str],
) -> tuple[str | None, str | None]:
    """Compare captured stdout and stderr against KiCad's expected normalized streams."""
    results: dict[str, str | None] = {}
    for name, exp, got_b, trunc in (
        ("stdout", expected_stdout, got_stdout, out_truncated),
        ("stderr", expected_stderr, got_stderr, err_truncated),
    ):
        if trunc:
            results[name] = (
                f"{name} exceeded maximum captured size ({R.MAX_STREAM_BYTES} bytes)"
            )
            continue
        diff = C.compare_stream(
            exp,
            got_b.decode("utf-8", "replace"),
            "/ref",
            run_root,
            "/ref_home",
            run_home,
            stream=name,
            allow_progress=False,
            allow_lock_warning=False,
            argv=argv,
        )
        results[name] = None if diff is None else f"{name} {diff}"
    return results["stdout"], results["stderr"]


def _run_candidate_export(
    program: str,
    argv: list[str],
    work_parent: Path,
    uid: int | None,
    gid: int | None,
    deadline: float,
) -> _ExportRun:
    """Run one `sch export pdf` invocation in a fresh isolated directory and return full
    execution status, captured streams, project tree delta, and output PDF bytes."""
    left = deadline - time.time()
    if left <= 0:
        return _ExportRun(
            None, True, "not run in time", b"", b"", False, False, "", "", None, None
        )

    work = tempfile.mkdtemp(prefix="pdfsem_", dir=work_parent)
    root = os.path.join(work, "p")
    home = os.path.join(work, "home")
    tmp = os.path.join(work, "tmp")
    try:
        os.makedirs(root)
        os.makedirs(home)
        os.makedirs(tmp)
        _write_fixture(Path(root))
        before = R.tree(root, ignore_transient=False)
        for sub in (root, home, tmp):
            os.chmod(sub, 0o700)
        if uid is not None and gid is not None:
            os.chmod(work, 0o711)
            for sub in (root, home, tmp):
                R._chown_tree(sub, uid, gid)

        user = _worker_name(uid)
        env = {
            "PATH": f"{os.path.dirname(program)}:/usr/local/bin:/usr/bin:/bin",
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "USER": user,
            "LOGNAME": user,
            "HOME": home,
            "TMPDIR": tmp,
            "PWD": root,
        }
        p: subprocess.Popen | None = None
        exec_err: str | None = None
        for attempt in range(R.LAUNCH_MAX_RETRIES + 1):
            try:
                p = subprocess.Popen(
                    [program, *argv],
                    cwd=root,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    user=uid,
                    group=gid,
                    extra_groups=[] if uid is not None else None,
                    start_new_session=True,
                )
                break
            except OSError as e:
                if e.errno in R.CANDIDATE_EXEC_ERRNOS:
                    exec_err = str(e)
                    break
                if (
                    e.errno in R.TRANSIENT_LAUNCH_ERRNOS
                    and attempt < R.LAUNCH_MAX_RETRIES
                ):
                    time.sleep(R.LAUNCH_BACKOFF_BASE * (2**attempt))
                    continue
                raise EvaluationError(f"pdf_semantics launch failed: {e}") from e

        if p is None:
            return _ExportRun(
                None,
                False,
                exec_err or "could not launch candidate",
                b"",
                b"",
                False,
                False,
                root,
                home,
                None,
                None,
            )

        rc: int | None = None
        timed_out = False
        leftover_procs = False
        out_b = b""
        err_b = b""
        out_trunc = False
        err_trunc = False
        try:
            out_b, err_b, out_trunc, err_trunc = R._communicate_bounded(
                p, min(PER_RUN_TIMEOUT, left), R.MAX_STREAM_BYTES
            )
            rc = p.returncode if p.returncode >= 0 else 128 - p.returncode
        except subprocess.TimeoutExpired:
            timed_out = True
        finally:
            if not timed_out and uid is not None and os.geteuid() == 0:
                p.wait()
                if R.detect_leftover_user_procs(uid):
                    leftover_procs = True
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            p.wait()
            if uid is not None and os.geteuid() == 0:
                R.kill_user(uid)
                R.clean_user_temp(uid)
                for sub in (root, home, tmp):
                    R._chown_tree(sub, 0, 0)
                os.chmod(work, 0o700)

        if timed_out:
            return _ExportRun(
                None, True, "timed out", b"", b"", False, False, root, home, None, None
            )
        if leftover_procs:
            return _ExportRun(
                rc,
                False,
                "background process left running",
                out_b,
                err_b,
                out_trunc,
                err_trunc,
                root,
                home,
                None,
                None,
            )
        if rc != 0:
            stderr_tail = err_b.decode("utf-8", errors="replace").strip()[:200]
            return _ExportRun(
                rc,
                False,
                f"exit {rc}: {stderr_tail}" if stderr_tail else f"exit {rc}",
                out_b,
                err_b,
                out_trunc,
                err_trunc,
                root,
                home,
                None,
                None,
            )

        out_rel = argv[argv.index("-o") + 1]
        if os.path.islink(root) or not os.path.isdir(root):
            return _ExportRun(
                rc,
                False,
                "run directory missing or replaced with symlink",
                out_b,
                err_b,
                out_trunc,
                err_trunc,
                root,
                home,
                "run directory missing or replaced with symlink",
                None,
            )
        after = R.tree(root, ignore_transient=False)
        files_err = _check_project_tree_delta(before, after, {out_rel})
        out_path = Path(root) / out_rel
        try:
            st = os.lstat(out_path)
            resolved = out_path.resolve(strict=True)
            inside = resolved.is_relative_to(Path(root).resolve())
        except (OSError, RuntimeError):
            return _ExportRun(
                rc,
                False,
                f"expected output {out_rel} not created",
                out_b,
                err_b,
                out_trunc,
                err_trunc,
                root,
                home,
                files_err or f"{out_rel}: missing",
                None,
            )
        if not (inside and stat.S_ISREG(st.st_mode)):
            return _ExportRun(
                rc,
                False,
                f"output {out_rel} is not a regular file",
                out_b,
                err_b,
                out_trunc,
                err_trunc,
                root,
                home,
                files_err or f"{out_rel}: not a regular file",
                None,
            )
        if st.st_size > MAX_PDF_BYTES:
            return _ExportRun(
                rc,
                False,
                f"output {out_rel} exceeds {MAX_PDF_BYTES} bytes",
                out_b,
                err_b,
                out_trunc,
                err_trunc,
                root,
                home,
                files_err,
                None,
            )
        return _ExportRun(
            rc,
            False,
            None,
            out_b,
            err_b,
            out_trunc,
            err_trunc,
            root,
            home,
            files_err,
            resolved.read_bytes(),
        )
    finally:
        if uid is not None and os.geteuid() == 0:
            try:
                R.kill_user(uid)
                R.clean_user_temp(uid)
            except EvaluationError:
                pass
        shutil.rmtree(work, ignore_errors=True)


def _check_rendered_appearance(
    pdf_bytes: bytes,
    case: PdfSemanticsCase,
    work_parent: Path,
    ref_pages: list[np.ndarray] | tuple[np.ndarray, ...] | None = None,
) -> str | None:
    """Compare each rendered schematic PDF page independently against the KiCad-rendered
    reference pages for this exact fixture using `render.compare_pages`."""
    expected_pages = (
        list(_load_pdf_reference_pages()) if ref_pages is None else list(ref_pages)
    )
    tmp_dir = tempfile.mkdtemp(prefix="pdfren_", dir=work_parent)
    try:
        pdf_path = os.path.join(tmp_dir, "out.pdf")
        with open(pdf_path, "wb") as f:
            f.write(pdf_bytes)
        return REN.compare_pages(expected_pages, pdf_path, "pdf")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def test_pdf_semantics(
    context: VerificationContext, *, check_render: bool = True
) -> CheckResult:
    """Run the 2-sheet hierarchical schematic PDF export with default options and each
    `--exclude-pdf-*` / `-D` variant, independently verifying exit code, streams, project
    file changes, parsed PDF semantics, and rendered appearance against KiCad references."""
    program = str(context.app / "bin" / "kicad-cli")
    uid = context.uid if os.geteuid() == 0 else None
    gid = context.gid if os.geteuid() == 0 else None

    ref_pages = _load_pdf_reference_pages() if check_render else None
    passed_cases = 0

    for case in PDF_SEMANTICS_CASES:
        argv = [
            "sch",
            "export",
            "pdf",
            *case.extra_flags,
            "-o",
            case.out_rel,
            "pdf_sem.kicad_sch",
        ]
        run = _run_candidate_export(
            program, argv, context.work, uid, gid, context.deadline
        )
        if (
            run.timed_out
            or run.exec_err is not None
            or run.pdf_bytes is None
            or run.rc != 0
        ):
            msg = run.exec_err or ("timed out" if run.timed_out else f"exit {run.rc}")
            context.outcomes[case.record] = {
                "exit": (False, msg),
                "stdout": (False, msg),
                "stderr": (False, msg),
                "files": (False, msg),
                "pdf_semantics": (False, msg),
                "render": (False, msg),
            }
            continue

        stdout_err, stderr_err = _check_export_streams(
            EXPECTED_PDF_STDOUT,
            EXPECTED_PDF_STDERR,
            run.stdout,
            run.stderr,
            run.out_truncated,
            run.err_truncated,
            run.root,
            run.home,
            argv,
        )

        try:
            info = inspect_schematic_pdf(run.pdf_bytes)
            sem_err = verify_pdf_semantics_info(info, case)
        except Exception as e:  # noqa: BLE001
            sem_err = f"invalid PDF structure ({e})"

        ren_err: str | None = None
        if check_render:
            ren_err = _check_rendered_appearance(
                run.pdf_bytes, case, context.work, ref_pages=ref_pages
            )

        out = {
            "exit": (True, ""),
            "stdout": (stdout_err is None, stdout_err or ""),
            "stderr": (stderr_err is None, stderr_err or ""),
            "files": (run.files_err is None, run.files_err or ""),
            "pdf_semantics": (sem_err is None, sem_err or ""),
            "render": (ren_err is None, ren_err or ""),
        }
        context.outcomes[case.record] = out
        if all(ok for ok, _ in out.values()):
            passed_cases += 1

    total = len(PDF_SEMANTICS_CASES)
    return CheckResult(
        "pdf_semantics",
        "passed" if passed_cases == total else "failed",
        f"{passed_cases} of {total} schematic PDF semantics checks pass",
        {
            "tests": float(total),
            "tests_passed": float(passed_cases),
        },
    )
