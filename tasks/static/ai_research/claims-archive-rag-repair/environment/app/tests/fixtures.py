"""Small archives built on the fly for the tests."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

from .pdfwriter import PdfWriter

INVOICE = "INVA2B3C4D"
MEMO = "MEMO5E6F7G"
FORM = "FORM8H9J2K"

# Words the OCR stand-in reports for the scanned form, in points from the top-left.
FORM_WORDS = [
    ("Inspection", (72.0, 100.0, 130.0, 112.0)),
    ("form", (134.0, 100.0, 158.0, 112.0)),
    ("Serial", (72.0, 130.0, 104.0, 142.0)),
    ("PX-55120", (110.0, 130.0, 160.0, 142.0)),
    ("Inspector", (72.0, 160.0, 122.0, 172.0)),
    ("Whitcombe", (128.0, 160.0, 190.0, 172.0)),
]

INVOICE_LINES = [
    ("Seal kit", "2", "45.00", "90.00"),
    ("Impeller", "1", "310.00", "310.00"),
    ("Labour", "3", "55.00", "165.00"),
]


def write_invoice(path: Path) -> None:
    pdf = PdfWriter()
    page = pdf.new_page()
    page.text(72, 80, "Invoice INV-31-00077", size=16, bold=True)
    page.text(72, 110, "Supplier: Morland Valves Limited")
    page.text(340, 110, "Date: 02/05/2025")
    cols = [70, 260, 330, 420, 520]
    top = 140
    row_h = 20
    rows = [("Description", "Qty", "Unit price", "Amount")] + INVOICE_LINES
    for i, row in enumerate(rows):
        y = top + i * row_h
        for x, text in zip(cols, row):
            page.text(x + 4, y + 14, text, bold=(i == 0))
    bottom = top + len(rows) * row_h
    for i in range(len(rows) + 1):
        page.line(cols[0], top + i * row_h, cols[-1], top + i * row_h)
    for x in cols:
        page.line(x, top, x, bottom)
    page.text(340, bottom + 30, "Total  565.00")
    pdf.save(path)


def write_memo(path: Path) -> None:
    pdf = PdfWriter()
    page = pdf.new_page()
    page.text(72, 80, "Reserve memo", size=14, bold=True)
    page.text(
        72,
        120,
        "Reserve held at 12,500.00 on claim CL-31-00912 pending the adjuster's report.",
    )
    page.text(72, 135, "The boiler at the Wigan site failed during a pressure test.")
    pdf.save(path)


def write_form_scan(path: Path) -> None:
    sheet = Image.new("L", (620, 877), 255)
    draw = ImageDraw.Draw(sheet)
    for i in range(8):
        draw.line([(40, 60 + i * 40), (580, 60 + i * 40)], fill=90, width=2)
    pdf = PdfWriter()
    page = pdf.new_page()
    page.image(0, 0, page.width, page.height, sheet)
    pdf.save(path)


def build_archive(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    write_invoice(root / f"{INVOICE}.pdf")
    write_memo(root / f"{MEMO}.pdf")
    write_form_scan(root / f"{FORM}.pdf")
    return root
