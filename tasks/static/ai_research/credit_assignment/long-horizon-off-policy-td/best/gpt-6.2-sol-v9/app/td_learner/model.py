"""Packet interning, sufficient statistics, and finite-sample regularization."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

import numpy as np
from scipy import sparse

if TYPE_CHECKING:
    from credit_lab.types import Episode, EnvSpec

MAX_OBSERVATIONS = 16_384
MAX_EDGES = 524_288


def firm_threshold(mean: np.ndarray, threshold: np.ndarray) -> np.ndarray:
    """Zero through one threshold, unchanged beyond twice the threshold."""
    magnitude = np.abs(mean)
    return np.sign(mean) * np.minimum(magnitude, 2.0 * np.maximum(magnitude - threshold, 0.0))


class EmpiricalModel:
    def __init__(self, spec: EnvSpec, evaluation: bool):
        self.actions = spec.num_actions
        self.slots = spec.max_active
        self.gamma = spec.gamma
        self.evaluation = evaluation
        self.ids: dict[bytes, int] = {}
        self.index = np.empty((0, self.actions, self.slots), dtype=np.int32)
        self.features = np.empty_like(self.index, dtype=np.float64)
        self.policy = np.empty((0, self.actions), dtype=np.float64)
        self.count = np.empty(0, dtype=np.float64)
        self.total = np.empty_like(self.count)
        self.square = np.empty_like(self.count)
        self.stop_count = np.empty_like(self.count)
        self.stop_total = np.empty_like(self.count)
        self.stop_square = np.empty_like(self.count)
        self.edges = sparse.csr_matrix((0, 0), dtype=np.float64)
        self.edge_mask: sparse.csr_matrix | None = None
        self._reserve(64)

    @property
    def size(self) -> int:
        return len(self.ids)

    def _reserve(self, capacity: int) -> None:
        old = self.index.shape[0]
        for name in ("index", "features", "policy", "count", "total", "square",
                     "stop_count", "stop_total", "stop_square"):
            arr = getattr(self, name)
            factor = self.actions if arr.ndim == 1 else 1
            grown = np.zeros((capacity * factor, *arr.shape[1:]), dtype=arr.dtype)
            grown[:old * factor] = arr
            setattr(self, name, grown)

    def _encode(self, episode: Episode) -> np.ndarray:
        """Intern exact packets (not hashes alone) in order of first occurrence."""
        index, values, policy = episode.feature_index, episode.feature_value, episode.target_probs
        behavior = episode.behavior_probs
        encoded = np.full(index.shape[0], -1, dtype=np.int32)
        end = len(encoded) - int(episode.discounts[-1] == 0)
        for tick in range(end):
            key = index[tick].tobytes() + values[tick].tobytes()
            if self.evaluation:
                assert policy is not None
                key += policy[tick].tobytes() + behavior[tick].tobytes()
            known = self.ids.get(key)
            if known is None:
                known = self.size
                if known == MAX_OBSERVATIONS:
                    continue
                if known == self.index.shape[0]:
                    self._reserve(min(known * 2, MAX_OBSERVATIONS))
                self.ids[key] = known
                self.index[known], self.features[known] = index[tick], values[tick]
                if self.evaluation:
                    self.policy[known] = policy[tick]
            encoded[tick] = known
        return encoded

    def add(self, episodes: Sequence[Episode]) -> bool:
        row_parts, next_parts, reward_parts, discount_parts = [], [], [], []
        for episode in episodes:
            if not episode.actions.size:
                continue
            encoded = self._encode(episode)
            keep = encoded[:-1] >= 0
            row_parts.append(encoded[:-1][keep] * self.actions + episode.actions[keep])
            next_parts.append(encoded[1:][keep])
            reward_parts.append(episode.rewards[keep])
            discount_parts.append(episode.discounts[keep])
        if not row_parts:
            return False
        rows = np.concatenate(row_parts)
        successors = np.concatenate(next_parts)
        reward = np.concatenate(reward_parts)
        discount = np.concatenate(discount_parts)
        nrows = self.size * self.actions
        self.count[:nrows] += np.bincount(rows, minlength=nrows)
        self.total[:nrows] += np.bincount(rows, weights=reward, minlength=nrows)
        self.square[:nrows] += np.bincount(rows, weights=reward**2, minlength=nrows)
        stopped = discount == 0.0
        stop_rows, stop_reward = rows[stopped], reward[stopped]
        if stop_rows.size:
            self.stop_count[:nrows] += np.bincount(stop_rows, minlength=nrows)
            self.stop_total[:nrows] += np.bincount(stop_rows, weights=stop_reward, minlength=nrows)
            self.stop_square[:nrows] += np.bincount(stop_rows, weights=stop_reward**2, minlength=nrows)
        keep = (successors >= 0) & (discount != 0.0)
        shape = (nrows, self.size)
        added = sparse.csr_matrix((discount[keep], (rows[keep], successors[keep])), shape=shape)
        self.edges.resize(shape)
        if self.edge_mask is not None:
            self.edge_mask.resize(shape)
            added = added.multiply(self.edge_mask)
        self.edges = self.edges + added
        if self.edge_mask is None and self.edges.nnz > MAX_EDGES:
            self.edges.sort_indices()
            self.edges.data[MAX_EDGES:] = 0.0
            self.edges.eliminate_zeros()
            self.edge_mask = self.edges.copy()
            self.edge_mask.data.fill(1.0)
        return True

    @staticmethod
    def _shrink(count: np.ndarray, total: np.ndarray, keys: np.ndarray,
                noise_variance: float, cutoff: float) -> np.ndarray:
        inv = 1.0 / np.maximum(count, 1.0)
        reward = total * inv
        _, group = np.unique(keys, return_inverse=True)
        group_count = np.bincount(group, weights=count)[group]
        group_inv = 1.0 / np.maximum(group_count, 1.0)
        group_mean = np.bincount(group, weights=total)[group] * group_inv
        shared = firm_threshold(group_mean, cutoff * np.sqrt(noise_variance * group_inv))
        difference = firm_threshold(reward - group_mean,
                                    2.5 * np.sqrt(noise_variance * np.maximum(inv - group_inv, 0.0)))
        return shared + difference

    def _regularize_rewards(self, count: np.ndarray, reward: np.ndarray, inv: np.ndarray) -> np.ndarray:
        """Keep sparse payoff evidence in mixed terminal/nonterminal rows."""
        nrows = len(count)
        stop_count = self.stop_count[:nrows]
        stop_total = self.stop_total[:nrows]
        stop_square = self.stop_square[:nrows]
        move_count = count - stop_count
        move_total = self.total[:nrows] - stop_total
        move_square = self.square[:nrows] - stop_square
        degrees = int(count.sum()) - np.count_nonzero(move_count) - np.count_nonzero(stop_count)
        if degrees <= 0:
            return reward
        stop_residual = np.maximum(stop_square - stop_total**2 / np.maximum(stop_count, 1.0), 0.0)
        move_residual = np.maximum(move_square - move_total**2 / np.maximum(move_count, 1.0), 0.0)
        noise_variance = float(stop_residual.sum() + move_residual.sum()) / degrees
        if noise_variance == 0.0:
            return reward
        row = np.arange(nrows, dtype=np.int64)
        parent = row // self.actions
        keys = -1 - row
        single = np.flatnonzero(np.diff(self.edges.indptr) == 1)
        mass = self.edges.data[self.edges.indptr[single]]
        deterministic = single[np.isclose(mass, self.gamma * move_count[single], rtol=1e-10, atol=0.0)]
        keys[deterministic] = (parent[deterministic] * self.size
                               + self.edges.indices[self.edges.indptr[deterministic]])
        move = self._shrink(move_count, move_total, keys, noise_variance, 4.0)
        if stop_count.any():
            stop = self._shrink(stop_count, stop_total, parent, noise_variance, 2.0)
            return (move_count * move + stop_count * stop) * inv
        return move

    def estimate(self, regularize: bool) -> tuple[np.ndarray, sparse.csr_matrix]:
        nrows = self.size * self.actions
        count = self.count[:nrows]
        denom = np.maximum(count, 1.0)
        inv = 1.0 / denom
        reward = self.total[:nrows] * inv
        if regularize:
            reward = self._regularize_rewards(count, reward, inv)
        probability = self.edges.copy()
        probability.data *= np.repeat(inv, np.diff(probability.indptr))
        missing = np.flatnonzero(count == 0)
        if missing.size:
            donor = count.reshape(self.size, self.actions).argmax(axis=1)
            parent = missing // self.actions
            sources = np.arange(nrows, dtype=np.int32)
            sources[missing] = parent * self.actions + donor[parent]
            probability = probability[sources]
            reward = reward[sources]
        return reward.reshape(self.size, self.actions), probability
