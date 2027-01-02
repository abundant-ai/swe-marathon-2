"""Page-image retrieval with ColQwen2 (late interaction over image patches)."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from pathlib import Path

import numpy as np
import pypdfium2 as pdfium
from PIL import Image

from ..gpu import torch_runtime
from ..ingest.images import full_page_image, page_images
from ..ingest.pdf import open_document, page_size, render_rgb
from .store import VisualStoreWriter

log = logging.getLogger(__name__)


def page_image(page: pdfium.PdfPage, render_dpi: int) -> Image.Image:
    """Render a page for the page retriever.

    Scans are rendered at the resolution they were scanned at, so no detail is lost;
    other pages at ``render_dpi``.
    """
    width, height = page_size(page)
    scan = full_page_image(page_images(page), width, height)
    dpi = scan.dpi if scan is not None else render_dpi
    return render_rgb(page, dpi)


class ColQwenEncoder:
    def __init__(
        self, model_path: str, device: str, max_pixels: int, query_batch_size: int
    ):
        torch = torch_runtime(device)
        from transformers import ColQwen2ForRetrieval, ColQwen2Processor

        self._torch = torch
        self.device = device
        self.max_pixels = max_pixels
        self.query_batch_size = query_batch_size
        self.processor = ColQwen2Processor.from_pretrained(model_path)
        self.model = (
            ColQwen2ForRetrieval.from_pretrained(model_path, dtype=torch.bfloat16)
            .to(device)
            .train(False)
        )
        log.info(
            "page retriever %s on %s (max_pixels=%d)", model_path, device, max_pixels
        )

    def _embed(self, inputs) -> list[np.ndarray]:
        inputs = inputs.to(self.device)
        with self._torch.inference_mode():
            embeddings = self.model(**inputs).embeddings
        mask = inputs["attention_mask"].bool()
        return [
            embeddings[i][mask[i]].float().cpu().numpy()
            for i in range(embeddings.shape[0])
        ]

    def encode_pages(self, images: Sequence[Image.Image]) -> list[np.ndarray]:
        return self._embed(self.processor(images=list(images), return_tensors="pt"))

    def encode_queries(self, texts: Sequence[str]) -> list[np.ndarray]:
        out: list[np.ndarray] = []
        for start in range(0, len(texts), self.query_batch_size):
            batch = list(texts[start : start + self.query_batch_size])
            out.extend(self._embed(self.processor(text=batch, return_tensors="pt")))
        return out


def encode_documents(
    documents: Sequence[tuple[str, Path]],
    encoder: ColQwenEncoder,
    root: Path,
    render_dpi: int,
) -> int:
    """Encode every page of every document into the visual store at ``root``."""
    writer = VisualStoreWriter(root)
    pages = 0
    try:
        for doc_id, path in documents:
            pdf = open_document(path)
            try:
                images = []
                for i in range(len(pdf)):
                    page = pdf[i]
                    try:
                        images.append(page_image(page, render_dpi))
                    finally:
                        page.close()
            finally:
                pdf.close()
            for number, vectors in enumerate(encoder.encode_pages(images), start=1):
                writer.add(doc_id, number, vectors)
            pages += len(images)
    finally:
        writer.close()
    return pages
