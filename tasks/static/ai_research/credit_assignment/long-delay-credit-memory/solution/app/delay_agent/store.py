"""Replay machinery: transitions aggregated into counts and reward moments.

Every environment step becomes a row ``(state key, action, next state key or
-1 at episode end, reward)``. Rows are buffered and merged into a table with
one entry per distinct ``(state, action, next state)`` holding the count, the
reward sum, and the sum of squared rewards. Nothing else about episodes is
kept, so memory grows with the number of distinct transitions, not steps.
"""

from __future__ import annotations

import numpy as np

TERMINAL = -1


class KeyIndex:
    """Stable integer ids for int64 keys, assigned in order of first appearance."""

    def __init__(self) -> None:
        self.sorted_keys = np.zeros(0, np.int64)
        self.sorted_ids = np.zeros(0, np.int64)
        self.keys = np.zeros(0, np.int64)  # by id

    def __len__(self) -> int:
        return len(self.keys)

    def find(self, keys: np.ndarray) -> np.ndarray:
        """Ids of ``keys``; -1 for keys not present."""
        out = np.full(len(keys), -1, np.int64)
        if not len(self.sorted_keys):
            return out
        pos = np.minimum(np.searchsorted(self.sorted_keys, keys), len(self.sorted_keys) - 1)
        hit = self.sorted_keys[pos] == keys
        out[hit] = self.sorted_ids[pos[hit]]
        return out

    def add(self, keys: np.ndarray) -> np.ndarray:
        """Ids of ``keys``, adding the new ones."""
        ids = self.find(keys)
        missing = ids < 0
        if missing.any():
            new = np.unique(keys[missing])
            start = len(self.keys)
            self.keys = np.concatenate([self.keys, new])
            merged = np.concatenate([self.sorted_keys, new])
            merged_ids = np.concatenate([self.sorted_ids, np.arange(start, start + len(new), dtype=np.int64)])
            order = np.argsort(merged, kind="stable")
            self.sorted_keys, self.sorted_ids = merged[order], merged_ids[order]
            ids = self.find(keys)
        return ids


class TransitionStore:
    """Buffered rows merged into an aggregate transition table.

    Args:
        num_actions: Number of actions.
    """

    def __init__(self, num_actions: int) -> None:
        self.num_actions = num_actions
        self.states = KeyIndex()
        self._buffer: list[tuple[np.ndarray, ...]] = []
        self.event = np.zeros(0, bool)  # by state id: whether the state was ever an event
        self.code = np.zeros(0, np.int64)  # sorted (state, action, next) codes
        self.count = np.zeros(0, np.float64)
        self.reward_sum = np.zeros(0, np.float64)
        self.reward_sq = np.zeros(0, np.float64)
        self._shift = 1 << 31

    def add(self, keys: np.ndarray, actions: np.ndarray, next_keys: np.ndarray, rewards: np.ndarray,
            events: np.ndarray) -> None:
        """Buffer rows; ``next_keys`` is ``TERMINAL`` where the episode ended; ``events`` flags event steps."""
        keep = keys >= 0
        self._buffer.append((keys[keep].copy(), actions[keep].astype(np.int64), next_keys[keep].copy(),
                             rewards[keep].astype(np.float64), events[keep].astype(bool)))

    def flush(self) -> None:
        """Merge buffered rows into the table."""
        if not self._buffer:
            return
        keys, actions, nxt, rewards, events = (np.concatenate(parts) for parts in zip(*self._buffer))
        self._buffer.clear()
        s = self.states.add(keys)
        n = np.where(nxt == TERMINAL, -1, self.states.add(np.where(nxt == TERMINAL, keys, nxt)))
        flags = np.zeros(len(self.states), bool)
        flags[:len(self.event)] = self.event
        flags[s[events]] = True
        self.event = flags
        code = (s * self.num_actions + actions) * self._shift + (n + 1)
        uniq, inverse = np.unique(code, return_inverse=True)
        add_n = np.bincount(inverse, minlength=len(uniq)).astype(np.float64)
        add_s = np.bincount(inverse, weights=rewards, minlength=len(uniq))
        add_q = np.bincount(inverse, weights=rewards * rewards, minlength=len(uniq))
        merged = np.concatenate([self.code, uniq])
        uniq2, inverse2 = np.unique(merged, return_inverse=True)
        m = len(uniq2)
        self.count = np.bincount(inverse2, weights=np.concatenate([self.count, add_n]), minlength=m)
        self.reward_sum = np.bincount(inverse2, weights=np.concatenate([self.reward_sum, add_s]), minlength=m)
        self.reward_sq = np.bincount(inverse2, weights=np.concatenate([self.reward_sq, add_q]), minlength=m)
        self.code = uniq2

    def table(self) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """``(state id, action, next id or -1, count, reward sum, reward square sum)`` per table entry."""
        self.flush()
        sa, nxt = np.divmod(self.code, self._shift)
        s, a = np.divmod(sa, self.num_actions)
        return s, a, nxt - 1, self.count, self.reward_sum, self.reward_sq
