"""Hybrid page retrieval: dense embeddings fused with BM25, optionally reranked by page image."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from .config import Retrieve as RetrieveSettings
from .config import Visual as VisualSettings
from .embed import TextEmbedder
from .index import Index
from .rerank import rerank
from .visual.store import VisualStore

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Hit:
    doc_id: str
    page: int
    score: float


def _minmax(values: np.ndarray) -> np.ndarray:
    lo, hi = float(values.min()), float(values.max())
    if hi - lo <= 1e-12:
        return np.zeros_like(values)
    return (values - lo) / (hi - lo)


class Retriever:
    def __init__(
        self,
        index: Index,
        embedder: TextEmbedder,
        settings: RetrieveSettings,
        visual: VisualSettings,
        page_encoder=None,
    ):
        self.index = index
        self.embedder = embedder
        self.settings = settings
        self.visual = visual
        self.page_encoder = page_encoder
        self.store: VisualStore | None = None
        if page_encoder is not None:
            store_root = index.root / "visual"
            if (store_root / "pages.json").exists():
                self.store = VisualStore(store_root)
            else:
                log.warning(
                    "visual search is on but %s has no page vectors; re-run ingest",
                    index.root,
                )

        passages = index.passages
        keys = sorted({(p.doc_id, p.page) for p in passages})
        self._pages = keys
        position = {key: i for i, key in enumerate(keys)}
        self._page_of = np.array(
            [position[(p.doc_id, p.page)] for p in passages], dtype=np.int64
        )

    def search(self, questions: Sequence[str], depth: int) -> list[list[Hit]]:
        """Top ``depth`` pages for each question, best first; ties go to the lower (doc_id, page)."""
        if not questions:
            return []
        if not self._pages:
            return [[] for _ in questions]
        queries = self.embedder.encode_queries(questions)
        dense = self.index.dense
        bm25 = self.index.bm25
        w = self.settings.dense_weight
        visual_queries = None
        if self.store is not None:
            visual_queries = self.page_encoder.encode_queries(list(questions))
            depth = max(depth, self.visual.rerank_depth)

        tie_order = np.arange(len(self._pages))
        results = []
        for qi, question in enumerate(questions):
            dense_scores = dense @ queries[qi].astype(np.float32)
            fused = w * _minmax(dense_scores) + (1.0 - w) * _minmax(
                bm25.scores(question)
            )
            page_scores = np.full(len(self._pages), -np.inf, dtype=np.float32)
            np.maximum.at(page_scores, self._page_of, fused.astype(np.float32))
            order = np.lexsort((tie_order, -page_scores))[:depth]
            hits = [Hit(*self._pages[i], float(page_scores[i])) for i in order]
            if visual_queries is not None:
                hits = rerank(
                    hits,
                    visual_queries[qi],
                    self.store,
                    self.visual.weight,
                    self.visual.rerank_depth,
                )
            results.append(hits)
        return results
