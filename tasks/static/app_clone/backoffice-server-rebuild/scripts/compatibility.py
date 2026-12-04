"""Record file-reader and back-office scenarios against the pinned Stockwell HTTP API."""

from __future__ import annotations

import base64
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from record_live import Run


# Inputs are read from the pinned private checkout. Only the recorded corpus ships.
FILES = {
    "pdfread": [
        "filters.pdf",
        "aes256.pdf",
        "cairo.pdf",
        "differences.pdf",
        "forms.pdf",
        "hybrid.pdf",
        "inherited.pdf",
        "quartz.pdf",
        "rc4_40.pdf",
        "rotated.pdf",
    ],
    "probe": [
        "alac.m4a",
        "av1_opus.mp4",
        "avix.avi",
        "boxes_64bit.mp4",
        "boxes_v1.mp4",
        "cbr.mp3",
        "extensible.wav",
        "laced.mkv",
        "live.webm",
        "mjpeg_pcm.avi",
        "mjpeg_pcm.mov",
        "mpeg4.3gp",
        "opus.ogg",
        "plain.mp3",
        "rotated.mp4",
        "screen.mov",
        "vbri.mp3",
        "voice.wav",
        "vorbis.ogg",
    ],
    "raster": [
        "big_baseline.jpg",
        "big_exif_thumbnail.png",
        "exif_orientation_2.jpg",
        "exif_orientation_4.jpg",
        "exif_orientation_5.jpg",
        "exif_orientation_7.jpg",
        "exif_southern.jpg",
        "gif_partial.gif",
        "gif_still_87a.gif",
        "gif_transparent.gif",
        "jpeg_grey.jpg",
        "jpeg_progressive_restart.jpg",
        "jpeg_rgb_adobe.jpg",
        "jpeg_ycck_adobe.jpg",
        "png_adam7_grey_1.png",
        "png_adam7_palette_4.png",
        "png_adam7_tiny.png",
        "png_grey_16_trns.png",
        "png_grey_8_trns.png",
    ],
}


def packing_note() -> bytes:
    """Build a one-page supplier packing note that mixes one- and two-byte font codes.

    The print driver embeds character maps for both glyph selection and text extraction.
    The second and third lines use PDF text positioning and spacing operators. The final
    cross-reference table uses byte offsets from the start of the document.

    Returns:
        A PDF carrying the packing note and its two font mappings.
    """

    def stream(data: bytes) -> bytes:
        """Wrap the bytes of a PDF content or character-map stream with its exact length.

        Args:
            data: Uncompressed stream contents.
        Returns:
            A PDF stream object body, ready to place in the cross-reference table.
        """
        return b"<< /Length %d >>\nstream\n" % len(data) + data + b"\nendstream"

    preamble = b"/CIDInit /ProcSet findresource begin 12 dict begin begincmap\n"
    codespace = b"2 begincodespacerange <00> <7F> <8000> <80FF> endcodespacerange\n"
    end = b"endcmap CMapName currentdict /CMap defineresource pop end end"
    collection = b"<< /Registry (Stockwell) /Ordering (Shipping) /Supplement 0 >>"
    encoding = (
        preamble
        + b"/CMapName /ShippingCodes def /CMapType 1 def /CIDSystemInfo "
        + collection
        + b" def\n"
        + codespace
        + b"1 begincidrange <41> <43> 1 endcidrange\n1 begincidchar <8001> 4 endcidchar\n"
        + end
    )
    unicode = (
        preamble
        + b"/CMapName /ShippingText def /CMapType 2 def /CIDSystemInfo "
        + collection
        + b" def\n"
        + codespace
        + b"1 beginbfrange <41> <43> [<0042> <004F> <0058>] endbfrange\n"
        b"1 beginbfchar <8001> <0031> endbfchar\n" + end
    )
    content = (
        b"BT /F1 11 Tf 12 TL 40 700 Td (Packing note) Tj (Line two) ' "
        b'0.5 1 (Line three) " 90 Tz 2 Ts T* [(Packed) -600 (today)] TJ ET\n'
        b"BT /F2 11 Tf 40 600 Td <4142438001> Tj ET"
    )
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 500 800] /Resources << /Font << /F1 4 0 R /F2 6 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>",
        stream(content),
        b"<< /Type /Font /Subtype /Type0 /BaseFont /Shipping /Encoding 7 0 R /ToUnicode 8 0 R /DescendantFonts [9 0 R] >>",
        stream(encoding),
        stream(unicode),
        b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /Shipping /CIDSystemInfo "
        + collection
        + b" /DW 600 /W [1 [600 600] 3 4 600] >>",
    ]
    pdf = bytearray(b"%PDF-1.5\n")
    offsets = []
    for index, obj in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf.extend(b"%d 0 obj\n" % index + obj + b"\nendobj\n")
    xref = len(pdf)
    pdf.extend(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1))
    for offset in offsets:
        pdf.extend(b"%010d 00000 n \n" % offset)
    pdf.extend(
        b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"
        % (len(objects) + 1, xref)
    )
    return bytes(pdf)


def record_file(run: Run, kind: str, name: str, data: bytes) -> None:
    """Upload an attachment and record the public readbacks for its format.

    Args:
        run: Fresh workspace in which to record the upload and dependent reads.
        kind: Upstream fixture family (pdfread, probe, or raster).
        name: File name sent to the upload endpoint.
        data: Original file contents.
    Raises:
        ValueError: The reference fails to accept an expected input or returns an
            unexpected status for the unsupported PDF encryption format.
    """
    status, stored = run.call(
        "admin",
        "POST",
        "/files",
        {"name": name, "content": base64.b64encode(data).decode("ascii")},
    )
    expected = 422 if name == "aes256.pdf" else 201
    if status != expected:
        raise ValueError(
            f"{name}: expected upload status {expected}, received {status}"
        )
    if status == 201:
        path = "/files/" + stored["id"]
        for read in {
            "pdfread": ("pdf", "text"),
            "raster": ("image", "thumbnail"),
            "probe": ("media",),
        }[kind]:
            run.call("admin", "GET", f"{path}/{read}")


def purchase_shortfall(run: Run) -> None:
    """Record a partial milk delivery, a reduced bill, and closure of the outstanding order.

    Args:
        run: Fresh workspace with the seeded dairy supplier. The recorder keeps both
            the refused transitions and the state the purchasing and finance APIs return.
    """
    lines = [{"sku": "MLK-WHL-12", "qty": 20}]
    _, order = run.call(
        "warehouse",
        "POST",
        "/purchase-orders",
        {"supplier": "SUP-0002", "warehouse": "COLD", "lines": lines},
    )
    path = "/purchase-orders/" + order["id"]
    receipt = {"n": 1, "qty": 10, "expiry": "2031-04-01"}
    run.call("warehouse", "POST", path + "/receipts", {"lines": [receipt]})
    run.call("finance", "POST", path + "/submit")
    run.call("finance", "POST", path + "/submit")
    run.call("finance", "POST", path + "/approve")
    run.call(
        "warehouse",
        "POST",
        path + "/receipts",
        {"lines": [receipt, receipt, dict(receipt, n=2)]},
    )
    run.call("warehouse", "POST", path + "/receipts", {"lines": [receipt]})
    bill_line = {"n": 1, "qty": 10, "unit_cost": order["lines"][0]["unit_cost"]}
    bill = {
        "reference": "DAIRY-20",
        "purchase_order": order["id"],
        "lines": [bill_line],
    }
    run.call(
        "finance", "POST", "/supplier-bills", dict(bill, lines=[bill_line, bill_line])
    )
    _, posted = run.call("finance", "POST", "/supplier-bills", bill)
    run.call("finance", "POST", "/supplier-bills", bill)
    run.call("finance", "POST", "/supplier-bills/" + posted["id"] + "/approve")
    run.call("warehouse", "POST", path + "/cancel")
    run.call("warehouse", "POST", path + "/cancel")
    run.call("viewer", "GET", path)
    for table in ("suppliers", "purchase_orders", "supplier_bills"):
        run.call(
            "finance",
            "POST",
            "/reports/query",
            {"query": f"select * from {table} order by id"},
        )


def report_formulas(run: Run) -> None:
    """Record report previews and the feedback staff see when correcting report formulas.

    Args:
        run: Fresh workspace. Each preview is checked against its entire tabular result
            or the reference's field and position information for a rejected formula.
    """
    for query in (
        "select * from users order by id",
        "select id, credit_limit + 5, credit_limit * 2, credit_limit / 0 from customers order by id",
        "select id, credit_limit not in (0, null), credit_limit not between 0 and 100 from customers order by id",
        "select id, if(active, true, false) from users order by id",
        "select id from customers where credit_limit in ('trade')",
        "select id from customers where credit_limit between 0 and 'high'",
        "select name from products where active > false",
        "select id from lots where expiry > '2031-02-30'",
        "select if(active, id, 1) from users",
        "select if(active, id) from users",
        "select concat(name, active) from users",
        "select min(active) from users",
        "select max(*) from users",
        "select *, count(*) from users group by role",
        "select count(*) from users group by 1",
        "select id from users having active",
        "select id from users order by 'name'",
        "select upper(name, role) from users",
        "select name from users order by name",
    ):
        run.call("finance", "POST", "/reports/query", {"query": query})


def scenarios(start: Callable[[str], Run], fixtures: Path) -> list[dict[str, Any]]:
    """Record each compatibility scenario in a separate workspace, in stable order.

    Args:
        start: Factory that opens a fresh workspace and recorder for a scenario ID.
        fixtures: The pinned upstream backend's tests/fixtures directory.
    Returns:
        Single-unit scenarios ready for the private corpus. Each response was read
        from the reference server, including binary content types, sizes and digests.
    """
    captured = []

    def record(scenario_id: str, theme: str, workflow: Callable[[Run], None]) -> None:
        """Record a single-unit workflow and release its HTTP connection.

        Args:
            scenario_id: Unique ID assigned to the workspace's sequence.
            theme: Existing reporting category for the scoring unit.
            workflow: Calls to make in the new workspace, in replay order.
        """
        run = start(scenario_id)
        try:
            workflow(run)
            steps = [
                {key: value for key, value in step.items() if key != "unit"}
                for step in run.steps
            ]
            captured.append({"id": run.id, "theme": theme, "steps": steps})
        finally:
            run.connection.close()

    used_ids: set[str] = set()
    for family, names in FILES.items():
        for name in names:
            scenario_id = f"media-extension-{family}-{Path(name).stem}"
            if scenario_id in used_ids:
                scenario_id += "-" + Path(name).suffix[1:]
            used_ids.add(scenario_id)
            record(
                scenario_id,
                "media",
                partial(
                    record_file,
                    kind=family,
                    name=name,
                    data=(fixtures / family / name).read_bytes(),
                ),
            )
    record(
        "supplier-packing-note-fonts",
        "media",
        partial(
            record_file, kind="pdfread", name="packing-note.pdf", data=packing_note()
        ),
    )
    record("partial-supplier-delivery", "purchasing", purchase_shortfall)
    record("report-formula-previews", "reports", report_formulas)
    return captured
