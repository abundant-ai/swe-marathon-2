"""Okapi BM25 over passages.

Term weights are computed once at ingest and stored as a sparse passage-by-term matrix,
so scoring a query is a sum of a few matrix columns.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

import numpy as np
from scipy import sparse

_TOKEN = re.compile(r"[a-z0-9]+")

STOPWORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "has",
        "have",
        "in",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "that",
        "the",
        "this",
        "to",
        "was",
        "were",
        "what",
        "which",
        "who",
        "will",
        "with",
        "how",
        "many",
        "much",
        "did",
        "does",
        "do",
        "any",
        "our",
        "we",
        "you",
        "your",
    ]
)


def tokenize(text: str) -> list[str]:
    return [t for t in _TOKEN.findall(text.lower()) if t not in STOPWORDS]


class Bm25Index:
    def __init__(self, vocab: dict[str, int], weights: sparse.csc_matrix):
        self.vocab = vocab
        self.weights = weights

    @property
    def n_passages(self) -> int:
        return self.weights.shape[0]

    @classmethod
    def build(cls, texts: Sequence[str], k1: float = 1.5, b: float = 0.75) -> Bm25Index:
        docs = [Counter(tokenize(t)) for t in texts]
        vocab: dict[str, int] = {}
        for term in sorted({term for doc in docs for term in doc}):
            vocab[term] = len(vocab)
        n = len(docs)
        lengths = np.array([sum(doc.values()) for doc in docs], dtype=np.float64)
        avg = float(lengths.mean()) if n and lengths.sum() else 1.0
        df = Counter(term for doc in docs for term in doc)
        idf = {
            term: math.log(1.0 + (n - df[term] + 0.5) / (df[term] + 0.5))
            for term in vocab
        }
        rows, cols, vals = [], [], []
        for i, doc in enumerate(docs):
            norm = k1 * (1.0 - b + b * lengths[i] / avg)
            for term, tf in doc.items():
                rows.append(i)
                cols.append(vocab[term])
                vals.append(idf[term] * tf * (k1 + 1.0) / (tf + norm))
        weights = sparse.csc_matrix(
            (np.asarray(vals, dtype=np.float32), (rows, cols)),
            shape=(n, len(vocab)),
            dtype=np.float32,
        )
        return cls(vocab, weights)

    def scores(self, query: str) -> np.ndarray:
        ids = sorted({self.vocab[t] for t in tokenize(query) if t in self.vocab})
        if not ids or self.n_passages == 0:
            return np.zeros(self.n_passages, dtype=np.float32)
        return np.asarray(self.weights[:, ids].sum(axis=1), dtype=np.float32).ravel()

    def save(self, root: Path) -> None:
        sparse.save_npz(root / "bm25.npz", self.weights.tocsc(), compressed=True)
        (root / "bm25_vocab.json").write_text(
            json.dumps(sorted(self.vocab, key=self.vocab.get))
        )

    @classmethod
    def load(cls, root: Path) -> Bm25Index:
        terms = json.loads((root / "bm25_vocab.json").read_text())
        weights = sparse.load_npz(root / "bm25.npz").tocsc()
        return cls({t: i for i, t in enumerate(terms)}, weights)
