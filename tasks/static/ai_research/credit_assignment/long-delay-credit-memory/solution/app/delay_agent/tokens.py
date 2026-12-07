"""Map observation vectors to discrete symbol ids.

Observations of these tasks are fixed vectors per underlying symbol, so two
observations are the same symbol exactly when their float32 bits are equal.
The table hashes the bits with integer arithmetic (exact and independent of
batch size) and assigns ids in order of first appearance.
"""

from __future__ import annotations

import numpy as np

UNKNOWN = -1


class SymbolTable:
    """Growing dictionary from observation vectors to small integer ids.

    Args:
        obs_dim: Observation length.
    """

    def __init__(self, obs_dim: int) -> None:
        rng = np.random.default_rng(12345)
        self.multipliers = rng.integers(1, 2**62, size=obs_dim, dtype=np.uint64) | np.uint64(1)
        self.hashes = np.zeros(0, np.uint64)  # sorted
        self.ids = np.zeros(0, np.int64)

    def __len__(self) -> int:
        return len(self.hashes)

    def hash(self, observations: np.ndarray) -> np.ndarray:
        """64-bit hash of each row's float32 bits."""
        bits = np.ascontiguousarray(observations, dtype=np.float32).view(np.uint32).astype(np.uint64)
        with np.errstate(over="ignore"):
            return (bits * self.multipliers).sum(axis=1, dtype=np.uint64) ^ (bits[:, 0] << np.uint64(32))

    def lookup(self, observations: np.ndarray, grow: bool) -> np.ndarray:
        """Symbol id of each observation row.

        Args:
            observations: ``(N, obs_dim)`` observations.
            grow: Add unseen observations as new symbols; otherwise they map to ``UNKNOWN``.
        """
        h = self.hash(observations)
        pos = np.searchsorted(self.hashes, h)
        found = (pos < len(self.hashes)) & (self.hashes[np.minimum(pos, len(self.hashes) - 1)] == h) \
            if len(self.hashes) else np.zeros(len(h), bool)
        out = np.full(len(h), UNKNOWN, np.int64)
        out[found] = self.ids[pos[found]]
        if grow and not found.all():
            new = np.unique(h[~found])
            start = len(self.hashes)
            merged = np.concatenate([self.hashes, new])
            ids = np.concatenate([self.ids, np.arange(start, start + len(new))])
            order = np.argsort(merged, kind="stable")
            self.hashes, self.ids = merged[order], ids[order]
            return self.lookup(observations, grow=False)
        return out
