"""Reading a page's embedded text layer."""

from __future__ import annotations

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c

from ..layout.lines import Char


def has_text_layer(textpage: pdfium.PdfTextPage, min_chars: int) -> bool:
    """True when the page carries at least ``min_chars`` non-blank characters of text.

    Scanned pages have no text layer (or only a stray page number), so they fall below
    the threshold and go to OCR instead.
    """
    text = textpage.get_text_range()
    return sum(1 for ch in text if not ch.isspace()) >= min_chars


def page_chars(textpage: pdfium.PdfTextPage, height: float) -> list[Char]:
    """Characters of the text layer with their font-height boxes, top-left origin.

    Spaces and line breaks that pdfium inserts between words are kept as blank
    characters so that word splitting can use them.
    """
    chars: list[Char] = []
    for i in range(textpage.count_chars()):
        code = pdfium_c.FPDFText_GetUnicode(textpage, i)
        if code == 0:
            continue
        ch = chr(code)
        if ch.isspace() or pdfium_c.FPDFText_IsGenerated(textpage, i):
            chars.append(Char(" ", 0.0, 0.0, 0.0, 0.0))
            continue
        try:
            left, bottom, right, top = textpage.get_charbox(i, loose=True)
        except pdfium.PdfiumError:
            continue
        chars.append(Char(ch, left, height - top, right, height - bottom))
    return chars
