"""Building an index from a directory of PDFs.

1. Every page is opened once. Pages with a text layer are laid out straight away (runs,
   reading order, tables); pages without one are queued for OCR.
2. Queued pages are rendered and OCR'd in a process pool, then laid out the same way.
3. Pages are chunked into passages, embedded and indexed for BM25.
4. With visual search on, every page image is encoded as well.
5. Everything is written to the index directory.

A page or document that cannot be read is logged and skipped; it never stops the run.
"""

from __future__ import annotations

import logging
import time
from collections import Counter
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium

from .. import __version__
from ..bm25 import Bm25Index
from ..chunk import page_passages
from ..config import Config
from ..embed import TextEmbedder
from ..index import PageRecord, write_index
from ..layout.lines import Word, group_runs, words_from_chars
from ..layout.order import reading_order, rows_text
from ..tables.extract import find_tables
from .images import full_page_image, page_images
from .ocr import OcrEngine, OcrJob, run_ocr
from .pdf import Rule, open_document, page_rules, page_size
from .text import has_text_layer, page_chars

log = logging.getLogger(__name__)


def layout_page(
    record: PageRecord, words: Sequence[Word], rules: Sequence[Rule], cfg: Config
) -> None:
    runs = group_runs(words, cfg.layout.row_tolerance, cfg.layout.run_gap)
    record.rows = reading_order(runs, cfg.layout.row_tolerance)
    record.tables = find_tables(runs, rules, cfg.tables)


def read_page(
    page: pdfium.PdfPage, doc_id: str, number: int, cfg: Config
) -> tuple[PageRecord, bool]:
    """Lay out a page from its text layer; returns the record and whether it still needs OCR."""
    width, height = page_size(page)
    record = PageRecord(doc_id, number, width, height, "text")
    textpage = page.get_textpage()
    try:
        if not has_text_layer(textpage, cfg.ingest.min_text_chars):
            scanned = full_page_image(page_images(page), width, height) is not None
            record.source = "scan" if scanned else "ocr"
            return record, True
        words = words_from_chars(page_chars(textpage, height))
    finally:
        textpage.close()
    rules = page_rules(page, cfg.tables.rule_max_thickness, cfg.tables.rule_min_length)
    layout_page(record, words, rules, cfg)
    return record, False


def list_documents(src_dir: Path) -> list[Path]:
    return sorted(
        p for p in src_dir.iterdir() if p.is_file() and p.suffix.lower() == ".pdf"
    )


def run_ingest(
    cfg: Config,
    src_dir: Path,
    index_dir: Path,
    *,
    embedder: TextEmbedder,
    ocr_factory: Callable[[], OcrEngine],
    page_encoder=None,
) -> dict[str, Any]:
    started = time.monotonic()
    src_dir = Path(src_dir).resolve()
    files = list_documents(src_dir)
    log.info("ingesting %d documents from %s", len(files), src_dir)

    records: list[PageRecord] = []
    documents: dict[str, dict[str, Any]] = {}
    readable: list[tuple[str, Path]] = []
    jobs: list[OcrJob] = []
    waiting: list[PageRecord] = []
    for path in files:
        doc_id = path.stem
        try:
            pdf = open_document(path)
        except Exception as exc:  # noqa: BLE001
            log.warning("skipping %s: %s", path.name, exc)
            continue
        try:
            documents[doc_id] = {"file": path.name, "pages": len(pdf)}
            readable.append((doc_id, path))
            for i in range(len(pdf)):
                try:
                    page = pdf[i]
                    try:
                        record, needs_ocr = read_page(page, doc_id, i + 1, cfg)
                    finally:
                        page.close()
                except Exception as exc:  # noqa: BLE001
                    log.warning("%s page %d unreadable: %s", doc_id, i + 1, exc)
                    records.append(PageRecord(doc_id, i + 1, 0.0, 0.0, "failed"))
                    continue
                records.append(record)
                if needs_ocr:
                    jobs.append(OcrJob(str(path), i, cfg.ingest.ocr_dpi))
                    waiting.append(record)
        finally:
            pdf.close()
    log.info(
        "text layers read in %.1fs; %d pages need OCR",
        time.monotonic() - started,
        len(jobs),
    )

    ocr_started = time.monotonic()
    for record, words in zip(
        waiting, run_ocr(jobs, ocr_factory, cfg.ingest.ocr_workers)
    ):
        if words is None:
            record.source = "failed"
            continue
        try:
            layout_page(record, words, [], cfg)
        except Exception as exc:  # noqa: BLE001
            log.warning(
                "%s page %d: layout failed after OCR: %s",
                record.doc_id,
                record.page,
                exc,
            )
            record.source = "failed"
    if jobs:
        log.info(
            "OCR of %d pages took %.1fs", len(jobs), time.monotonic() - ocr_started
        )

    passages = [
        passage
        for record in records
        for passage in page_passages(
            record.doc_id, record.page, rows_text(record.rows), cfg.chunk.max_chars
        )
    ]
    dense = embedder.encode_passages([p.text for p in passages])
    bm25 = Bm25Index.build([p.text for p in passages], cfg.bm25.k1, cfg.bm25.b)
    log.info("%d passages embedded and indexed", len(passages))

    index_dir = Path(index_dir)
    visual_pages = 0
    if page_encoder is not None:
        from ..visual.colqwen import encode_documents

        visual_started = time.monotonic()
        visual_pages = encode_documents(
            readable, page_encoder, index_dir / "visual", cfg.visual.render_dpi
        )
        log.info(
            "page images encoded for %d pages in %.1fs",
            visual_pages,
            time.monotonic() - visual_started,
        )

    sources = Counter(r.source for r in records)
    manifest = {
        "service_version": __version__,
        "source": str(src_dir),
        "documents": documents,
        "counts": {
            "documents": len(documents),
            "pages": len(records),
            "passages": len(passages),
            "tables": sum(len(r.tables) for r in records),
            "visual_pages": visual_pages,
            "page_sources": dict(sorted(sources.items())),
        },
        "settings": {
            "embedder": cfg.models.embedder,
            "chunk_max_chars": cfg.chunk.max_chars,
            "visual": page_encoder is not None,
        },
    }
    write_index(index_dir, manifest, records, passages, dense, bm25)
    elapsed = time.monotonic() - started
    log.info("index written to %s in %.1fs", index_dir, elapsed)
    return {**manifest["counts"], "seconds": round(elapsed, 1)}
