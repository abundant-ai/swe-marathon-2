"""Constructing the model-backed components from settings.

Model libraries are imported here and in the adapters only, so the rest of the service
(and its tests) runs without them.
"""

from __future__ import annotations

import functools
from collections.abc import Callable

from .config import Config
from .ingest.ocr import OcrEngine, OcrSettings, TesseractOcr


def load_embedder(cfg: Config):
    from .embed import BgeEmbedder

    return BgeEmbedder(
        cfg.models.embedder,
        cfg.runtime.device,
        cfg.embed.batch_size,
        cfg.embed.query_prefix,
    )


def load_answerer(cfg: Config):
    from .answer.vlm import QwenVlAnswerer

    return QwenVlAnswerer(
        cfg.models.answerer,
        cfg.runtime.device,
        cfg.answer.batch_size,
        cfg.answer.max_new_tokens,
    )


def load_page_encoder(cfg: Config):
    """The page-image encoder, or ``None`` while visual search is switched off."""
    if not cfg.visual.enabled:
        return None
    from .visual.colqwen import ColQwenEncoder

    return ColQwenEncoder(
        cfg.models.page_retriever,
        cfg.runtime.device,
        cfg.visual.max_pixels,
        cfg.visual.query_batch_size,
    )


def ocr_factory(cfg: Config) -> Callable[[], OcrEngine]:
    settings = OcrSettings(cfg.models.tessdata, cfg.ingest.ocr_lang, cfg.ingest.ocr_psm)
    return functools.partial(TesseractOcr, settings)
