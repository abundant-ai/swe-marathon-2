"""OCR for pages without a usable text layer.

Pages are rendered and recognised in worker processes (one Tesseract instance per
worker). Results come back in job order, so the index does not depend on scheduling.
"""

from __future__ import annotations

import logging
import multiprocessing
import os
from collections.abc import Callable, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from typing import Protocol

from PIL import Image

from ..layout.lines import Word
from .pdf import open_document, render_gray

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class OcrSettings:
    tessdata: str
    lang: str = "eng"
    psm: int = 3


@dataclass(frozen=True)
class OcrJob:
    path: str
    page_index: int
    dpi: int


class OcrEngine(Protocol):
    def read(
        self, image: Image.Image, dpi: int
    ) -> list[tuple[str, tuple[int, int, int, int]]]:
        """Return recognised words with pixel boxes (left, top, right, bottom)."""


class TesseractOcr:
    """Word-level recognition with Tesseract through tesserocr."""

    def __init__(self, settings: OcrSettings):
        import tesserocr

        self._tesserocr = tesserocr
        self._api = tesserocr.PyTessBaseAPI(
            path=settings.tessdata,
            lang=settings.lang,
            psm=settings.psm,
            oem=tesserocr.OEM.LSTM_ONLY,
        )

    def read(
        self, image: Image.Image, dpi: int
    ) -> list[tuple[str, tuple[int, int, int, int]]]:
        tess = self._tesserocr
        self._api.SetImage(image)
        self._api.SetSourceResolution(dpi)
        self._api.Recognize()
        iterator = self._api.GetIterator()
        if iterator is None:
            return []
        level = tess.RIL.WORD
        words = []
        for item in tess.iterate_level(iterator, level):
            text = item.GetUTF8Text(level)
            box = item.BoundingBox(level)
            if not text or not text.strip() or box is None:
                continue
            words.append((text.strip(), tuple(box)))
        return words


def _recognise(engine: OcrEngine, job: OcrJob, cache: dict) -> list[Word]:
    """Render one page and OCR it; ``cache`` keeps the last opened document."""
    if cache.get("path") != job.path:
        previous = cache.pop("doc", None)
        cache.pop("path", None)
        if previous is not None:
            previous.close()
        cache["doc"] = open_document(job.path)
        cache["path"] = job.path
    page = cache["doc"][job.page_index]
    try:
        image = render_gray(page, job.dpi)
    finally:
        page.close()
    scale = 72.0 / job.dpi
    return [
        Word(text, left * scale, top * scale, right * scale, bottom * scale)
        for text, (left, top, right, bottom) in engine.read(image, job.dpi)
    ]


_worker_engine: OcrEngine | None = None
_worker_cache: dict = {}


def _init_worker(factory: Callable[[], OcrEngine]) -> None:
    global _worker_engine
    # One recognition thread per worker process; the pool provides the parallelism.
    os.environ["OMP_THREAD_LIMIT"] = "1"
    _worker_engine = factory()


def _attempt(engine: OcrEngine, job: OcrJob, cache: dict) -> list[Word] | str:
    try:
        return _recognise(engine, job, cache)
    # Reported by the caller; one bad page must not stop the run.
    except Exception as exc:  # noqa: BLE001
        return f"{type(exc).__name__}: {exc}"


def _run_job(job: OcrJob) -> list[Word] | str:
    return _attempt(_worker_engine, job, _worker_cache)


def run_ocr(
    jobs: Sequence[OcrJob], factory: Callable[[], OcrEngine], workers: int
) -> list[list[Word] | None]:
    """OCR every job; a page that fails yields ``None``."""
    if not jobs:
        return []
    if workers <= 1:
        engine = factory()
        cache: dict = {}
        results = [_attempt(engine, job, cache) for job in jobs]
        if cache.get("doc") is not None:
            cache["doc"].close()
    else:
        context = multiprocessing.get_context("spawn")
        with ProcessPoolExecutor(
            max_workers=min(workers, len(jobs)),
            mp_context=context,
            initializer=_init_worker,
            initargs=(factory,),
        ) as pool:
            results = list(pool.map(_run_job, jobs, chunksize=1))
    out: list[list[Word] | None] = []
    for job, result in zip(jobs, results):
        if isinstance(result, str):
            log.warning(
                "ocr failed on %s page %d: %s", job.path, job.page_index + 1, result
            )
            out.append(None)
        else:
            out.append(result)
    return out
