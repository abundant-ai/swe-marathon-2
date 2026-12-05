"""Recover cell ownership from a reprint of the published HTML."""

from __future__ import annotations

import argparse
import html
import json
import math
import re
import subprocess
import sys
import tempfile
import unicodedata
from collections import defaultdict
from collections.abc import Sequence
from html.parser import HTMLParser
from pathlib import Path
from typing import TYPE_CHECKING, NotRequired, TypedDict
from urllib.parse import quote

if TYPE_CHECKING:
    from pymupdf import Page


type Word = tuple[float, float, float, float, str, int, int, int]
type Bounds = Sequence[float]
type PixelBox = tuple[int, int, int, int]
type Region = tuple[int, int, int, int, int]
type PDFFrame = list[list[float] | int]


class SourceToken(TypedDict):
    """Public marker ownership, normalized token text and repeat permission."""

    cell: str
    text: str
    repeats: bool


type Tokens = dict[str, SourceToken]


class Glyph(TypedDict):
    """One visible or invisible character and its PDF-point bounds."""

    c: str
    bbox: Bounds


class Span(TypedDict):
    """One span of raw PDF text."""

    chars: list[Glyph]


class Line(TypedDict):
    """One line of raw PDF text."""

    spans: list[Span]


class Block(TypedDict):
    """Raw PDF block, which may have no text lines."""

    number: int
    lines: NotRequired[list[Line]]


class Layout(TypedDict):
    """The text-block portion of a raw PDF page extraction."""

    blocks: list[Block]


Link = TypedDict("Link", {"uri": NotRequired[str], "from": Bounds})


class Canvas(TypedDict):
    """Public page dimensions in pixels and the registered PDF-point frame."""

    width: int
    height: int
    pdf_frame: PDFFrame


class SourceCell(TypedDict):
    """Fields from a public logical cell needed to write navigation records."""

    id: str
    kind: str
    text: str
    headers: list[str] | None


class Catalogue(TypedDict):
    """Public document identity and logical cells."""

    document: str
    cells: list[SourceCell]


class NavigationCell(TypedDict):
    """Exact heading semantics and clickable pixel regions for a logical cell."""

    text: str
    headers: list[str] | None
    regions: list[list[int]]


class Navigation(TypedDict):
    """One complete document map emitted to the public exporter."""

    document: str
    cells: dict[str, NavigationCell]


MARKER = "https://reprint.invalid/c/"


class CellAnnotator(HTMLParser):
    """Insert one synthetic URI per token of the published table markup."""

    def __init__(self) -> None:
        """Initialize empty buffers for processing a single public document."""
        super().__init__(convert_charrefs=True)
        self.output: list[str] = []
        self.cells: list[str | None] = []
        self.raw_tag: str | None = None
        self.header_depth = 0
        self.tokens: Tokens = {}

    def handle_decl(self, decl: str) -> None:
        """Retain a parser-provided document declaration for print mode."""
        self.output.append(f"<!{decl}>")

    def handle_comment(self, comment: str) -> None:
        """Copy a comment body to the reconstructed markup unchanged."""
        self.output.append(f"<!--{comment}-->")

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Keep original opening markup and record public cell or raw-text scope.

        Args:
            tag: Parser-normalized element name.
            attrs: Decoded attributes, including an optional public cell ID.
        """
        self.output.append(self.get_starttag_text())
        if tag in {"td", "th"}:
            self.cells.append(dict(attrs).get("data-cell"))
        if tag == "thead":
            self.header_depth += 1
        if tag in {"style", "script"}:
            self.raw_tag = tag

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Copy a self-closing element without entering an ownership scope.

        Args:
            tag: Parser-normalized element name.
            attrs: Its decoded attributes, preserved through the raw tag spelling.
        """
        self.output.append(self.get_starttag_text())

    def handle_endtag(self, tag: str) -> None:
        """Copy the closing element and end its parser-tracked scope if needed."""
        self.output.append(f"</{tag}>")
        if tag in {"td", "th"}:
            self.cells.pop()
        if tag == "thead":
            self.header_depth -= 1
        if tag == self.raw_tag:
            self.raw_tag = None

    def handle_data(self, data: str) -> None:
        """Mark visible cell tokens as text is decoded from the public HTML.

        Args:
            data: Parser-provided decoded text or raw CSS and script text.
                Text runs inside cells get distinct URIs. Prose remains unmarked.
        """
        if self.raw_tag:
            self.output.append(data)
            return
        cell = self.cells[-1] if self.cells else None
        if not cell:
            self.output.append(html.escape(data))
            return
        for token in re.findall(r"\s+|\S+", data):
            if token.isspace():
                self.output.append(token)
                continue
            uri = f"{MARKER}{quote(cell, safe='')}/{len(self.tokens)}"
            self.tokens[uri] = {
                "cell": cell,
                "text": visible(token),
                "repeats": self.header_depth > 0,
            }
            self.output.append(f'<a class="word" href="{uri}">{html.escape(token)}</a>')


def print_pdf(source: Path, target: Path, scratch: Path) -> None:
    """Print the instrumented public HTML in the offline agent image.

    Args:
        source: Absolute file path to local HTML with embedded print resources.
        target: Output PDF path inside the document's temporary directory.
        scratch: Directory in which to create and remove the browser profile.

    Raises:
        subprocess.SubprocessError: The sandboxed browser times out or fails.
        OSError: The browser or scratch resources cannot be opened.
    """
    # The publication tools run in the offline agent environment with Chromium's sandbox enabled.
    with tempfile.TemporaryDirectory(dir=scratch) as profile:
        subprocess.run(
            [
                "chromium",
                "--headless",
                "--disable-gpu",
                "--disable-sync",
                "--disable-background-networking",
                "--disable-extensions",
                "--disable-default-apps",
                "--no-first-run",
                "--no-default-browser-check",
                "--host-resolver-rules=MAP * ~NOTFOUND",
                "--no-pdf-header-footer",
                "--export-tagged-pdf",
                f"--user-data-dir={profile}",
                f"--print-to-pdf={target}",
                source.as_uri(),
            ],
            check=True,
            timeout=90,
            stdout=subprocess.DEVNULL,
        )


def same_raster(publication: Path, number: int, pdf: Path, scratch: Path) -> bool:
    """Rasterize one reprint page and check its decoded pixels for exact agreement.

    Args:
        publication: Public directory holding the delivered page PNGs.
        number: One-based page index for both renditions.
        pdf: Reprinted PDF with ownership links.
        scratch: Directory where the temporary PNG may be replaced.

    Returns:
        Whether both images have the same dimensions, mode and pixels.

    Raises:
        subprocess.SubprocessError: The rasterizer fails or times out.
        OSError: A rendering input or image cannot be accessed or decoded.
    """
    from PIL import Image

    path = scratch / "canvas.png"
    path.unlink(missing_ok=True)
    subprocess.run(
        [
            "pdftoppm",
            "-f",
            str(number),
            "-l",
            str(number),
            "-singlefile",
            "-r",
            "144",
            "-png",
            str(pdf),
            str(path.with_suffix("")),
        ],
        check=True,
        timeout=60,
    )
    with (
        Image.open(publication / f"page-{number:04d}.png") as delivered,
        Image.open(path) as current,
    ):
        return (current.mode, current.size, current.tobytes()) == (
            delivered.mode,
            delivered.size,
            delivered.tobytes(),
        )


def frame(page: Page) -> PDFFrame:
    """Read a PDF page's media box, crop box, visible rectangle and rotation.

    Args:
        page: Open PDF page whose geometry is measured in PDF points.

    Returns:
        Geometry in the public page manifest's order and JSON-compatible shape.
    """
    return [list(page.mediabox), list(page.cropbox), list(page.rect), page.rotation]


def word_box(word: Word, width: float, height: float, canvas: Canvas) -> PixelBox:
    """Convert a natural word's PDF bounds to a half-open raster rectangle.

    Args:
        word: Native word tuple beginning with four PDF-point coordinates.
        width: Positive width of the matching PDF page in points.
        height: Positive height of the matching PDF page in points.
        canvas: Public raster page record giving its pixel dimensions.

    Returns:
        Left and top floored, right and bottom ceiled, all clipped to the canvas.

    Raises:
        ValueError: The projected bounds contain no raster pixels.
    """
    x_scale = canvas["width"] / width
    y_scale = canvas["height"] / height
    left, top, right, bottom = word[:4]
    box = (
        max(0, math.floor(left * x_scale)),
        max(0, math.floor(top * y_scale)),
        min(canvas["width"], math.ceil(right * x_scale)),
        min(canvas["height"], math.ceil(bottom * y_scale)),
    )
    if box[0] >= box[2] or box[1] >= box[3]:
        raise ValueError("cell word has no raster extent")
    return box


def visible(text: str) -> str:
    """Return normalized text without spacing or soft, invisible break characters."""
    return re.sub(r"[\s\u200b\u00ad]", "", unicodedata.normalize("NFKC", text))


def center(box: Bounds) -> tuple[float, float]:
    """Find the midpoint of left, top, right and bottom PDF-point edges."""
    left, top, right, bottom = box[:4]
    return (left + right) / 2, (top + bottom) / 2


def contains(box: Bounds, x: float, y: float) -> bool:
    """Test a point against half-open rectangle edges in the same PDF units."""
    left, top, right, bottom = box[:4]
    return left <= x < right and top <= y < bottom


def assign_words(
    words: Sequence[Word], layout: Layout, links: Sequence[Link], tokens: Tokens
) -> tuple[list[tuple[str, Word]], dict[str, str]]:
    """Assign native words to public cells from one matched page's link geometry.

    Args:
        words: Natural PDF words and their block and line identities.
        layout: Instrumented page's extracted glyphs in matching layout.
        links: Instrumented page link rectangles in PDF points.
        tokens: All document markers with public cell IDs and normalized text.

    Returns:
        Owned words and the raw visible glyph text matched per marker, in page
        extraction order. Keeping the strings raw allows normalization after wraps.

    Raises:
        ValueError: A link has no glyph, a glyph is duplicated, or ownership is ambiguous.
        KeyError: A marker URI does not belong to the instrumented document.
    """
    buckets = defaultdict(list)
    expected = set()
    for link in links:
        uri = link.get("uri")
        if not uri or not uri.startswith(MARKER):
            continue
        if not tokens[uri]["text"]:
            continue
        expected.add(uri)
        left, top, right, bottom = link["from"]
        for x in range(int(left // 32), int(right // 32) + 1):
            for y in range(int(top // 32), int(bottom // 32) + 1):
                buckets[x, y].append((uri, link["from"]))

    by_line = defaultdict(list)
    for index, word in enumerate(words):
        if visible(word[4]):
            by_line[word[5], word[6]].append(index)
    glyphs = defaultdict(list)
    matched: dict[str, list[str]] = defaultdict(list)
    seen_glyphs: set[tuple[str, str, tuple[float, ...]]] = set()
    for block in layout["blocks"]:
        for number, line in enumerate(block.get("lines", ())):
            positions = by_line[block["number"], number]
            for span in line["spans"]:
                for char in span["chars"]:
                    if not visible(char["c"]):
                        continue
                    x, y = center(char["bbox"])
                    choices = [i for i in positions if contains(words[i][:4], x, y)]
                    if len(choices) != 1:
                        raise ValueError(
                            "a glyph does not identify a unique natural word"
                        )
                    hits = {
                        uri
                        for uri, box in buckets[int(x // 32), int(y // 32)]
                        if contains(box, x, y)
                    }
                    if len(hits) > 1:
                        raise ValueError(
                            "a glyph has conflicting cell annotations or markers"
                        )
                    owner = None
                    if hits:
                        uri = hits.pop()
                        identity = (uri, char["c"], tuple(char["bbox"]))
                        if identity in seen_glyphs:
                            raise ValueError("a marker has duplicate glyph geometry")
                        seen_glyphs.add(identity)
                        matched[uri].append(char["c"])
                        owner = tokens[uri]["cell"]
                    glyphs[choices[0]].append((owner, char["c"]))

    if matched.keys() != expected:
        raise ValueError("a visible annotation is missing its natural glyphs")
    selected = []
    for positions in by_line.values():
        for index in positions:
            word = words[index]
            parts = glyphs[index]
            owners = {owner for owner, _ in parts}
            if len(owners) != 1 or visible("".join(c for _, c in parts)) != visible(
                word[4]
            ):
                raise ValueError("a word contains missing glyphs or mixed owners")
            owner = owners.pop()
            if owner is not None:
                selected.append((owner, word))
    return selected, {uri: "".join(chars) for uri, chars in matched.items()}


def disjoint_regions(regions: Sequence[Region]) -> list[list[int]]:
    """Tile one logical cell's existing pixel union without overlapping boxes.

    Args:
        regions: One-based page numbers and half-open pixel bounds of owned words.

    Returns:
        JSON-ready boxes in page and row order covering exactly the same pixels.
    """
    bands = defaultdict(list)
    for page, left, top, right, bottom in regions:
        for y in range(top, bottom):
            bands[page, y].append((left, right))
    result = []
    previous = {}
    for (page, y), intervals in sorted(bands.items()):
        merged = []
        for left, right in sorted(intervals):
            if merged and left <= merged[-1][1]:
                merged[-1] = merged[-1][0], max(right, merged[-1][1])
            else:
                merged.append((left, right))
        current = {}
        for left, right in merged:
            box = previous.get((page, left, right))
            if box is not None and box[4] == y:
                box[4] = y + 1
            else:
                box = [page, left, y, right, y + 1]
                result.append(box)
            current[page, left, right] = box
        previous = current
    return result


def glyph_sequence_matches(token: SourceToken, fragments: Sequence[str]) -> bool:
    """Check the glyph text matched to one visible HTML token across pages.

    Args:
        token: Canonical visible text and whether the source is in a repeating header.
        fragments: Unnormalized glyph strings in document order, one per matching page.

    Returns:
        Whether the fragments establish one exact occurrence, or successive complete
        header occurrences with boundaries between pages. A single occurrence can
        wrap or cross pages. Incomplete or ambiguous repeats fail the check.
    """
    expected = token["text"]
    if visible("".join(fragments)) == expected:
        return True
    if not token["repeats"]:
        return False
    pending = []
    complete = 0
    for fragment in fragments:
        pending.append(fragment)
        if visible("".join(pending)) == expected:
            pending.clear()
            complete += 1
    return not pending and complete >= 2


def navigation_map(
    catalogue: Catalogue,
    regions: dict[str, list[Region]],
    tokens: Tokens,
    observed: dict[str, list[str]],
) -> Navigation:
    """Require document-wide public token coverage before producing navigation JSON.

    Args:
        catalogue: Public logical cell IDs, text and header relationships.
        regions: Recovered natural word boxes keyed by cell ID.
        tokens: Instrumented HTML marker inventory including invisible tokens.
        observed: Matched glyph text fragments per marker, in physical page order.

    Returns:
        A fresh document result with the original text and heading ID semantics.

    Raises:
        ValueError: A token is missing or disagrees with the assigned glyph text,
            or the registered cell coverage disagrees with the catalogue.
    """
    expected_tokens = {uri for uri, token in tokens.items() if token["text"]}
    if observed.keys() != expected_tokens:
        raise ValueError("reprint has an unmatched visible HTML token")
    for uri, fragments in observed.items():
        if not glyph_sequence_matches(tokens[uri], fragments):
            raise ValueError(
                "assigned glyph sequence differs from its visible HTML token"
            )
    cells = {cell["id"]: cell for cell in catalogue["cells"]}
    expected_cells = {key for key, cell in cells.items() if cell["kind"] == "text"}
    if regions.keys() != expected_cells:
        raise ValueError("reprint and catalogue disagree about visible cells")
    return {
        "document": catalogue["document"],
        "cells": {
            key: {
                "text": cell["text"],
                "headers": cell["headers"],
                "regions": disjoint_regions(regions.get(key, [])),
            }
            for key, cell in cells.items()
        },
    }


def reprint(catalogue_path: Path) -> Navigation:
    """Reconstruct one public document using the offline publication tools.

    Args:
        catalogue_path: Public catalogue beside the delivered HTML, PDF and PNGs.

    Returns:
        The exporter's document map after frame, pixel and token checks succeed.

    Raises:
        ValueError: The reprint cannot establish the delivered layout or ownership.
        OSError: A required source or temporary file fails an I/O operation.
        subprocess.SubprocessError: Chromium or the rasterizer does not succeed.
    """
    import pymupdf

    publication = catalogue_path.parent
    catalogue: Catalogue = json.loads(catalogue_path.read_bytes())
    frames: list[Canvas] = json.loads((publication / "pages.json").read_bytes())
    regions: dict[str, list[Region]] = defaultdict(list)
    observed: dict[str, list[str]] = defaultdict(list)
    annotator = CellAnnotator()
    annotator.feed((publication / "edition.html").read_text(encoding="utf-8"))
    annotator.close()
    with tempfile.TemporaryDirectory() as temporary:
        scratch = Path(temporary)
        html_path = scratch / "edition.html"
        pdf_path = scratch / "edition.pdf"
        html_path.write_text("".join(annotator.output), encoding="utf-8")
        print_pdf(html_path, pdf_path, scratch)
        with (
            pymupdf.open(pdf_path) as annotated,
            pymupdf.open(publication / "edition.pdf") as natural,
        ):
            if len(annotated) != len(frames) or len(natural) != len(frames):
                raise ValueError("reprint page count differs")
            for number, (page, delivered, canvas) in enumerate(
                zip(annotated, natural, frames), 1
            ):
                if (
                    frame(page) != canvas["pdf_frame"]
                    or frame(delivered) != canvas["pdf_frame"]
                ):
                    raise ValueError(f"reprint page frame differs on page {number}")
                words = delivered.get_text("words", flags=0)
                if [w[:5] for w in page.get_text("words", flags=0)] != [
                    w[:5] for w in words
                ]:
                    raise ValueError(f"reprint words differ on page {number}")
                if not same_raster(publication, number, pdf_path, scratch):
                    raise ValueError(f"reprint pixels differ on page {number}")
                owned, found = assign_words(
                    words,
                    page.get_text("rawdict", flags=0),
                    page.get_links(),
                    annotator.tokens,
                )
                for uri, fragment in found.items():
                    observed[uri].append(fragment)
                for cell, word in owned:
                    box = word_box(
                        word, delivered.rect.width, delivered.rect.height, canvas
                    )
                    regions[cell].append((number, *box))
    return navigation_map(catalogue, regions, annotator.tokens, observed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--catalogue", required=True, type=Path)
    result = reprint(parser.parse_args().catalogue)
    sys.stdout.buffer.write(
        json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    )
