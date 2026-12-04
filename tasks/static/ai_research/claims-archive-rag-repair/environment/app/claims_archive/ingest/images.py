"""Raster images placed on a page."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c

from .pdf import page_size, to_top_left


@dataclass(frozen=True)
class PageImage:
    bbox: tuple[float, float, float, float]
    px_width: int
    px_height: int

    @property
    def area(self) -> float:
        x0, y0, x1, y1 = self.bbox
        return max(x1 - x0, 0.0) * max(y1 - y0, 0.0)

    @property
    def dpi(self) -> float:
        """Horizontal resolution of the image as placed on the page."""
        width_in = max(self.bbox[2] - self.bbox[0], 1e-3) / 72.0
        return self.px_width / width_in


def page_images(page: pdfium.PdfPage) -> list[PageImage]:
    _, height = page_size(page)
    found = []
    for obj in page.get_objects(filter=[pdfium_c.FPDF_PAGEOBJ_IMAGE], max_depth=0):
        try:
            px_w, px_h = obj.get_px_size()
        except pdfium.PdfiumError:
            continue
        found.append(
            PageImage(to_top_left(obj.get_bounds(), height), int(px_w), int(px_h))
        )
    return found


def full_page_image(
    images: Sequence[PageImage], width: float, height: float, coverage: float = 0.9
) -> PageImage | None:
    """The image that covers (nearly) the whole page, as on a scanned sheet, if any."""
    page_area = width * height
    best = max(images, key=lambda im: im.area, default=None)
    if best is not None and best.area >= coverage * page_area:
        return best
    return None
