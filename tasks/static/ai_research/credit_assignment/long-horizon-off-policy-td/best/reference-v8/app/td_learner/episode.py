"""Vectorized preparation of one episode in compressed feature coordinates.

An episode touches only the features of the states it visits. Mapping those to 0..m-1 lets every
per-step vector operation cost O(m) instead of O(d); the result is identical because the updates
of one episode change no other coordinates.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class LocalEpisode:
    """One episode with features re-indexed into its own coordinates.

    Attributes:
        support: ``(m,)`` global feature indices of the local coordinates.
        index: ``(T+1, A, k)`` local indices.
        value: ``(T+1, A, k)`` feature values (0 in unused slots).
    """

    support: np.ndarray
    index: np.ndarray
    value: np.ndarray


def localize(feature_index: np.ndarray, feature_value: np.ndarray) -> LocalEpisode:
    """Compress the episode's active features."""
    active = feature_value != 0
    support = np.unique(feature_index[active])
    index = np.searchsorted(support, feature_index).clip(0, max(support.size - 1, 0))
    value = np.where(active, feature_value, 0.0)
    return LocalEpisode(support, index.astype(np.int64), value)


def greedy(q: np.ndarray) -> np.ndarray:
    """Uniform over the maximizing actions, ``(A,)`` -> ``(A,)``."""
    best = q == q.max()
    return best / best.sum()


def expected_next(index: np.ndarray, value: np.ndarray, pi: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Sparse sum_a pi(a) phi(x, a) from ``(A, k)`` slots."""
    weighted = value * pi[:, None]
    keep = weighted != 0
    return index[keep], weighted[keep]
