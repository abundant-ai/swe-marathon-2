"""Reranking text hits by page-image similarity.

The text retriever's best pages are re-scored with late interaction (MaxSim) between
the question's token vectors and each page's patch vectors, and the two scores are
fused after min-max scaling over the candidates.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Sequence
from typing import TYPE_CHECKING

import numpy as np

from .visual.store import VisualStore

if TYPE_CHECKING:
    from .retrieve import Hit


def maxsim(query: np.ndarray, page: np.ndarray) -> float:
    """Late-interaction similarity: each query token's best patch, averaged."""
    if query.size == 0 or page.size == 0:
        return 0.0
    sims = query.astype(np.float32) @ page.astype(np.float32).T
    return float(sims.max(axis=1).sum() / page.shape[0])


def _minmax(values: np.ndarray) -> np.ndarray:
    lo, hi = float(values.min()), float(values.max())
    if hi - lo <= 1e-12:
        return np.zeros_like(values)
    return (values - lo) / (hi - lo)


def rerank(
    hits: Sequence[Hit],
    query: np.ndarray,
    store: VisualStore,
    weight: float,
    depth: int,
) -> list[Hit]:
    head, tail = list(hits[:depth]), list(hits[depth:])
    if len(head) < 2:
        return list(hits)
    text = np.array([h.score for h in head], dtype=np.float32)
    visual = np.array(
        [
            maxsim(query, vectors)
            if (vectors := store.page_vectors(h.doc_id, h.page)) is not None
            else 0.0
            for h in head
        ],
        dtype=np.float32,
    )
    fused = (1.0 - weight) * _minmax(text) + weight * _minmax(visual)
    rescored = [dataclasses.replace(h, score=float(s)) for h, s in zip(head, fused)]
    rescored.sort(key=lambda h: (-h.score, h.doc_id, h.page))
    return rescored + tail
