"""Exact-match indices for feature rows and joint actions.

The learner treats every distinct state feature vector as one model state and
every distinct observation row of an agent as one observation id. Lookups
never insert, so queries leave the learner unchanged.
"""

from __future__ import annotations

import numpy as np


class RowIndex:
    """Assigns consecutive ids to distinct float rows, by their exact bytes."""

    def __init__(self, width: int) -> None:
        """Create an empty index for rows of ``width`` floats."""
        self.ids: dict[bytes, int] = {}
        self.rows: list[np.ndarray] = []
        self.width = width
        self._matrix: np.ndarray | None = None

    def __len__(self) -> int:
        """Number of distinct rows seen."""
        return len(self.ids)

    def add(self, rows: np.ndarray) -> np.ndarray:
        """Ids of ``rows`` (shape ``(n, width)``), inserting unseen rows; ``(n,)`` int64."""
        rows = np.ascontiguousarray(rows, dtype=np.float64)
        out = np.empty(len(rows), dtype=np.int64)
        for k, row in enumerate(rows):
            key = row.tobytes()
            found = self.ids.get(key)
            if found is None:
                found = len(self.ids)
                self.ids[key] = found
                self.rows.append(row.copy())
                self._matrix = None
            out[k] = found
        return out

    def matrix(self) -> np.ndarray:
        """``(len, width)`` stacked rows in id order (rebuilt after insertions)."""
        if self._matrix is None or len(self._matrix) != len(self.rows):
            self._matrix = np.stack(self.rows) if self.rows else np.zeros((0, self.width))
        return self._matrix

    def lookup(self, rows: np.ndarray, matrix: np.ndarray | None = None) -> np.ndarray:
        """Ids of ``rows`` without inserting: exact match, else the nearest row of ``matrix``; -1 if empty.

        Args:
            rows: ``(n, width)`` rows.
            matrix: The rows known at the last fit, from :meth:`matrix`. Ids at or above its length
                (rows added since) count as unknown.
        """
        limit = len(self.ids) if matrix is None else len(matrix)
        rows = np.ascontiguousarray(rows, dtype=np.float64)
        out = np.full(len(rows), -1, dtype=np.int64)
        missing = []
        for k, row in enumerate(rows):
            found = self.ids.get(row.tobytes())
            if found is None or found >= limit:
                missing.append(k)
            else:
                out[k] = found
        if missing and matrix is not None and len(matrix):
            query = rows[missing]
            dist = (matrix ** 2).sum(1)[None, :] - 2.0 * query @ matrix.T
            out[missing] = dist.argmin(1)
        return out


def joint_codes(actions: np.ndarray, num_actions: int) -> np.ndarray:
    """Joint action numbers of per-agent actions ``(..., N)``, agent 0 most significant."""
    actions = np.asarray(actions, dtype=np.int64)
    out = np.zeros(actions.shape[:-1], dtype=np.int64)
    for i in range(actions.shape[-1]):
        out = out * num_actions + actions[..., i]
    return out


def decode_joint(codes: np.ndarray, num_agents: int, num_actions: int) -> np.ndarray:
    """Per-agent actions ``(..., N)`` of joint action numbers."""
    codes = np.asarray(codes, dtype=np.int64)
    place = num_actions ** np.arange(num_agents - 1, -1, -1, dtype=np.int64)
    return (codes[..., None] // place) % num_actions
