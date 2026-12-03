"""A very small PDF writer for test fixtures.

It writes text in the standard Helvetica fonts, straight lines and greyscale JPEG
images, which is all the tests need. Coordinates are given from the page's top-left
corner (text at its baseline), like the boxes the service produces.
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image

A4 = (595.276, 841.89)


def _escape(text: str) -> bytes:
    raw = text.encode("cp1252")
    return raw.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


@dataclass
class Page:
    width: float = A4[0]
    height: float = A4[1]
    ops: list[bytes] = field(default_factory=list)
    images: list[bytes] = field(default_factory=list)
    image_sizes: list[tuple[int, int]] = field(default_factory=list)

    def text(
        self, x: float, y: float, text: str, size: float = 10, bold: bool = False
    ) -> None:
        font = b"/F2" if bold else b"/F1"
        self.ops.append(
            b"BT "
            + font
            + b" %.2f Tf 1 0 0 1 %.2f %.2f Tm (" % (size, x, self.height - y)
            + _escape(text)
            + b") Tj ET"
        )

    def line(
        self, x0: float, y0: float, x1: float, y1: float, width: float = 0.6
    ) -> None:
        self.ops.append(
            b"%.2f w %.2f %.2f m %.2f %.2f l S"
            % (width, x0, self.height - y0, x1, self.height - y1)
        )

    def image(
        self, x0: float, y0: float, x1: float, y1: float, picture: Image.Image
    ) -> None:
        buf = io.BytesIO()
        picture.convert("L").save(buf, format="JPEG", quality=85)
        name = len(self.images)
        self.images.append(buf.getvalue())
        self.image_sizes.append(picture.size)
        self.ops.append(
            b"q %.2f 0 0 %.2f %.2f %.2f cm /Im%d Do Q"
            % (x1 - x0, y1 - y0, x0, self.height - y1, name)
        )


class PdfWriter:
    def __init__(self) -> None:
        self.pages: list[Page] = []

    def new_page(self) -> Page:
        page = Page()
        self.pages.append(page)
        return page

    def save(self, path: str | Path) -> None:
        objects: list[bytes] = [b"", b"", b""]
        objects[2] = (
            b"<< /F1 << /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
            b" /F2 << /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >> >>"
        )
        kids = []
        for page in self.pages:
            xobjects = []
            for i, (data, (w, h)) in enumerate(zip(page.images, page.image_sizes)):
                objects.append(
                    b"<< /Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace /DeviceGray"
                    b" /BitsPerComponent 8 /Filter /DCTDecode /Length %d >>\nstream\n"
                    % (w, h, len(data))
                    + data
                    + b"\nendstream"
                )
                xobjects.append(b"/Im%d %d 0 R" % (i, len(objects)))
            content = b"\n".join(page.ops)
            objects.append(
                b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream"
            )
            content_ref = len(objects)
            resources = b"<< /Font 3 0 R /XObject << " + b" ".join(xobjects) + b" >> >>"
            objects.append(
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %.3f %.3f] /Resources "
                % (page.width, page.height)
                + resources
                + b" /Contents %d 0 R >>" % content_ref
            )
            kids.append(b"%d 0 R" % len(objects))
        objects[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
        objects[1] = (
            b"<< /Type /Pages /Kids [" + b" ".join(kids) + b"] /Count %d >>" % len(kids)
        )

        out = io.BytesIO()
        out.write(b"%PDF-1.4\n")
        offsets = []
        for number, body in enumerate(objects, start=1):
            offsets.append(out.tell())
            out.write(b"%d 0 obj\n" % number + body + b"\nendobj\n")
        xref = out.tell()
        out.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1))
        for offset in offsets:
            out.write(b"%010d 00000 n \n" % offset)
        out.write(
            b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"
            % (len(objects) + 1, xref)
        )
        Path(path).write_bytes(out.getvalue())
