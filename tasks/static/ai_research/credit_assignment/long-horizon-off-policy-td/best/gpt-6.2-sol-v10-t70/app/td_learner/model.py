"""Observation registry and sufficient statistics of the episode model."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

import numpy as np
from scipy import sparse

if TYPE_CHECKING:
    from credit_lab.types import Episode


class EpisodeModel:
    """Row order is first-observation order, then action index. Column 0 is terminal."""

    def __init__(self, actions: int, slots: int, dimension: int, evaluation: bool) -> None:
        self.actions = actions
        self.slots = slots
        self.dimension = dimension
        self.evaluation = evaluation
        self.labels: dict[bytes, int] = {}
        self.index = np.empty((0, actions, slots), dtype=np.int32)
        self.value = np.empty((0, actions, slots), dtype=np.float64)
        self.policy = np.empty((0, actions), dtype=np.float64)
        self.features = sparse.csr_matrix((0, dimension), dtype=np.float64)
        self.feature_scale = np.zeros(dimension, dtype=np.float64)
        self.count = np.empty(0, dtype=np.float64)
        self.reward_sum = np.empty(0, dtype=np.float64)
        self.reward_squares = np.empty(0, dtype=np.float64)
        self.terminal_reward_sum = np.empty(0, dtype=np.float64)
        self.terminal_reward_squares = np.empty(0, dtype=np.float64)
        self.edges = sparse.csr_matrix((0, 1), dtype=np.float64)

    @property
    def states(self) -> int:
        return len(self.labels)

    def _encode(self, episode: Episode, new_index: list, new_value: list,
                new_policy: list) -> np.ndarray:
        """Use exact byte equality, including the recorded policy in evaluation."""
        stop = episode.length + int(episode.discounts[-1] > 0)
        index_rows = episode.feature_index[:stop]
        value_rows = episode.feature_value[:stop]
        policy_rows = episode.target_probs
        if self.evaluation and policy_rows is None:
            raise ValueError("evaluation episodes must record target_probs")
        ids = np.full(episode.length + 1, -1, dtype=np.int32)
        labels = self.labels
        for step, (index, value) in enumerate(zip(index_rows, value_rows)):
            key = index.tobytes() + value.tobytes()
            if self.evaluation:
                policy = policy_rows[step]
                key += policy.tobytes()
            label = labels.get(key)
            if label is None:
                label = len(labels)
                labels[key] = label
                new_index.append(index)
                new_value.append(value)
                if self.evaluation:
                    new_policy.append(policy)
            ids[step] = label
        return ids

    def _append_observations(self, index: list, value: list, policy: list) -> None:
        """Keep the original slot order for greedy decisions and a CSR view for fits."""
        index = np.stack(index)
        value = np.stack(value)
        self.index = np.concatenate((self.index, index))
        self.value = np.concatenate((self.value, value))
        if self.evaluation:
            self.policy = np.concatenate((self.policy, np.stack(policy)))
        rows = index.shape[0] * self.actions
        block = sparse.csr_matrix(
            (value.ravel(), index.ravel(), np.arange(rows + 1, dtype=np.int32) * self.slots),
            shape=(rows, self.dimension),
        )
        block.sum_duplicates()
        block.eliminate_zeros()
        np.maximum.at(self.feature_scale, block.indices, np.abs(block.data))
        self.features = sparse.vstack((self.features, block), format="csr")

    def add(self, episodes: Sequence[Episode]) -> bool:
        """Add one batch; neither rewards nor features of prior episodes are replayed."""
        new_index, new_value, new_policy = [], [], []
        rows, cols, rewards, discounts = [], [], [], []
        for episode in episodes:
            if episode.length == 0:
                continue
            ids = self._encode(episode, new_index, new_value, new_policy)
            rows.append(ids[:-1] * self.actions + episode.actions)
            cols.append(np.where(episode.discounts > 0, ids[1:] + 1, 0))
            rewards.append(episode.rewards)
            discounts.append(np.where(episode.discounts > 0, episode.discounts, 1.0))
        if not rows:
            return False
        num_rows = self.states * self.actions
        if new_index:
            self._append_observations(new_index, new_value, new_policy)
            self.count.resize(num_rows)
            self.reward_sum.resize(num_rows)
            self.reward_squares.resize(num_rows)
            self.terminal_reward_sum.resize(num_rows)
            self.terminal_reward_squares.resize(num_rows)
            self.edges.resize((num_rows, self.states + 1))
        row = np.concatenate(rows)
        col = np.concatenate(cols)
        reward = np.concatenate(rewards)
        square = reward**2
        self.count += np.bincount(row, minlength=num_rows)
        self.reward_sum += np.bincount(row, weights=reward, minlength=num_rows)
        self.reward_squares += np.bincount(row, weights=square, minlength=num_rows)
        terminal = col == 0
        if terminal.any():
            self.terminal_reward_sum += np.bincount(row[terminal], weights=reward[terminal], minlength=num_rows)
            self.terminal_reward_squares += np.bincount(row[terminal], weights=square[terminal], minlength=num_rows)
        increment = sparse.csr_matrix((np.concatenate(discounts), (row, col)), shape=self.edges.shape)
        self.edges = self.edges + increment
        return True
