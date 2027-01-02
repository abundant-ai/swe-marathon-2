"""Dense text embeddings (bge-small-en-v1.5 through sentence-transformers)."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Protocol

import numpy as np

from .gpu import torch_runtime

log = logging.getLogger(__name__)


class TextEmbedder(Protocol):
    def encode_passages(self, texts: Sequence[str]) -> np.ndarray:
        """L2-normalised float32 vectors, one row per text."""

    def encode_queries(self, texts: Sequence[str]) -> np.ndarray:
        """L2-normalised float32 vectors, one row per query."""


class BgeEmbedder:
    def __init__(
        self, model_path: str, device: str, batch_size: int, query_prefix: str
    ):
        torch_runtime(device)
        from sentence_transformers import SentenceTransformer

        self.model = SentenceTransformer(
            model_path, device=device, local_files_only=True
        )
        self.model.train(False)
        self.batch_size = batch_size
        self.query_prefix = query_prefix
        log.info("embedder %s on %s", model_path, device)

    def _encode(self, texts: Sequence[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, 0), dtype=np.float32)
        vectors = self.model.encode(
            list(texts),
            batch_size=self.batch_size,
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
        )
        return np.ascontiguousarray(vectors, dtype=np.float32)

    def encode_passages(self, texts: Sequence[str]) -> np.ndarray:
        return self._encode(texts)

    def encode_queries(self, texts: Sequence[str]) -> np.ndarray:
        return self._encode([self.query_prefix + t for t in texts])
