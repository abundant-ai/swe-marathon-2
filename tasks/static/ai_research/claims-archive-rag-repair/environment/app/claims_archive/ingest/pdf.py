"""Thin helpers over pdfium for the parts of a page the service reads.

All boxes leaving this module are in PDF points with the origin at the page's top-left
corner and y growing downwards, which is the convention used everywhere else in the
service (index, tables, citations).
"""

from __future__ import annotations

import ctypes
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c
from PIL import Image

_SEGMENT_MOVETO = pdfium_c.FPDF_SEGMENT_MOVETO
_SEGMENT_BEZIERTO = pdfium_c.FPDF_SEGMENT_BEZIERTO


@dataclass(frozen=True)
class Rule:
    """A straight horizontal or vertical stroke, e.g. a table ruling."""

    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def horizontal(self) -> bool:
        return (self.x1 - self.x0) >= (self.y1 - self.y0)


def open_document(path: str | Path) -> pdfium.PdfDocument:
    return pdfium.PdfDocument(str(path))


def page_size(page: pdfium.PdfPage) -> tuple[float, float]:
    width, height = page.get_size()
    return float(width), float(height)


def render_gray(page: pdfium.PdfPage, dpi: float) -> Image.Image:
    """Render a page to an 8-bit greyscale image at ``dpi``."""
    bitmap = page.render(scale=dpi / 72.0, grayscale=True)
    try:
        return bitmap.to_pil().convert("L")
    finally:
        bitmap.close()


def render_rgb(page: pdfium.PdfPage, dpi: float) -> Image.Image:
    bitmap = page.render(scale=dpi / 72.0)
    try:
        return bitmap.to_pil().convert("RGB")
    finally:
        bitmap.close()


def to_top_left(
    box: tuple[float, float, float, float], height: float
) -> tuple[float, float, float, float]:
    """Convert a (left, bottom, right, top) PDF box to (x0, y0, x1, y1) from the top-left."""
    left, bottom, right, top = box
    return (left, height - top, right, height - bottom)


def _path_points(obj: pdfium.PdfObject) -> list[list[tuple[float, float, bool]]]:
    """Return the subpaths of a path object as lists of (x, y, is_curve) in page space."""
    a, b, c, d, e, f = obj.get_matrix().get()
    subpaths: list[list[tuple[float, float, bool]]] = []
    x = ctypes.c_float()
    y = ctypes.c_float()
    for i in range(pdfium_c.FPDFPath_CountSegments(obj)):
        seg = pdfium_c.FPDFPath_GetPathSegment(obj, i)
        if not seg or not pdfium_c.FPDFPathSegment_GetPoint(seg, x, y):
            continue
        kind = pdfium_c.FPDFPathSegment_GetType(seg)
        px = a * x.value + c * y.value + e
        py = b * x.value + d * y.value + f
        if kind == _SEGMENT_MOVETO or not subpaths:
            subpaths.append([(px, py, False)])
        else:
            subpaths[-1].append((px, py, kind == _SEGMENT_BEZIERTO))
        if pdfium_c.FPDFPathSegment_GetClose(seg) and len(subpaths[-1]) > 1:
            first = subpaths[-1][0]
            subpaths[-1].append((first[0], first[1], False))
    return subpaths


def page_rules(
    page: pdfium.PdfPage, max_thickness: float, min_length: float
) -> list[Rule]:
    """Collect horizontal and vertical strokes and hairline fills drawn on the page."""
    _, height = page_size(page)
    rules: list[Rule] = []
    fill_mode = ctypes.c_int()
    stroke = ctypes.c_int()
    for obj in page.get_objects(filter=[pdfium_c.FPDF_PAGEOBJ_PATH], max_depth=0):
        if not pdfium_c.FPDFPath_GetDrawMode(obj, fill_mode, stroke):
            continue
        left, bottom, right, top = obj.get_bounds()
        width, tall = right - left, top - bottom
        if fill_mode.value and not stroke.value:
            # Filled hairlines are a common way of drawing rules.
            if tall <= max_thickness and width >= min_length:
                y = height - (top + bottom) / 2.0
                rules.append(Rule(left, y, right, y))
            elif width <= max_thickness and tall >= min_length:
                x = (left + right) / 2.0
                rules.append(Rule(x, height - top, x, height - bottom))
            continue
        if not stroke.value:
            continue
        for points in _path_points(obj):
            for (x0, y0, _), (x1, y1, curve) in pairwise(points):
                if curve:
                    continue
                if abs(y1 - y0) <= 0.5 and abs(x1 - x0) >= min_length:
                    y = height - (y0 + y1) / 2.0
                    rules.append(Rule(min(x0, x1), y, max(x0, x1), y))
                elif abs(x1 - x0) <= 0.5 and abs(y1 - y0) >= min_length:
                    x = (x0 + x1) / 2.0
                    rules.append(Rule(x, height - max(y0, y1), x, height - min(y0, y1)))
    return rules
