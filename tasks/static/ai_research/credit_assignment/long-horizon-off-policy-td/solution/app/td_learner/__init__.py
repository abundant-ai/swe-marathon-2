"""Adaptive-memory model targets for off-policy linear value learning.

The learner keeps every step's packet (its features and, in evaluation, the policies' probabilities)
and a short history of the distinct packets before it. A context tree (``memory``) decides how much
of that history each step's state needs; the tree's leaves are the states of an empirical model,
which is solved exactly for the target policy (or greedily in control) and projected onto the
features with the behavior data's visit weights.

Features that an exogenous process drives (``exogenous``) are removed from the packets that the
memory and the model see, so they do not split states; the readout still fits every feature of
the rows actually visited.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Literal

import numpy as np

from .denoise import CALIBRATION_SAMPLE, Denoiser
from .exogenous import Detector
from .memory import eligible, future_hashes, grow, leaves, outcomes, prefix_hashes, run_history, window_for
from .model import EmpiricalModel
from .planning import plan
from .projection import fit

if TYPE_CHECKING:
    from credit_lab.types import Episode, EnvSpec

__all__ = ["Learner", "make_learner"]

# The memory tree is relearned whenever the stored data has grown by this factor since the last time.
REBUILD_GROWTH = 1.25


class Learner:
    """Plan on a model whose states are adaptive-memory contexts; expose only a linear readout."""

    def __init__(self, spec: EnvSpec, mode: Literal["evaluation", "control"]):
        if mode not in ("evaluation", "control"):
            raise ValueError(f"unsupported mode: {mode!r}")
        self.spec, self.evaluation = spec, mode == "evaluation"
        self.model = EmpiricalModel(spec, self.evaluation)
        self.theta = np.zeros(spec.feature_dim, dtype=np.float64)
        self.value = np.empty(0, dtype=np.float64)
        self.reward_regularization = True
        self.one_backup = False
        # exogenous features, found from the data; packets are the rows without them
        self.detector = Detector(spec.feature_dim, spec.num_actions, spec.max_active)
        # evaluation only: under a policy that reads the features, the actions would depend on an
        # exogenous process, and nothing would make its features irrelevant
        self.detector.enabled &= mode == "evaluation"
        self.drop = np.empty(0, dtype=np.int64)
        # rows that never repeat exactly (sensor noise) are clustered; a cluster stands for a row
        self.denoiser = Denoiser()
        self.raw_cluster: list[int] = []  # the cluster of each raw row, -1 for an exact row
        self.dropped = np.zeros(spec.feature_dim, dtype=bool)  # membership mask of ``drop``
        self.raw_ids: dict[bytes, int] = {}
        self.raw_index: list[np.ndarray] = []
        self.raw_features: list[np.ndarray] = []
        self.raw_target: list[np.ndarray | None] = []
        self.raw_behavior: list[np.ndarray] = []
        self.raw_packet: list[int] = []  # the packet of each raw row
        self.raw = np.empty(0, dtype=np.int64)  # raw row id of each stored step
        self.readout_keys = np.empty(0, dtype=np.int64)  # (state, raw row, action) visits for the readout
        self.readout_counts = np.empty(0, dtype=np.float64)
        self.readout_rows = 1  # the raw-row count the stored keys were encoded with
        self.raw_rows_index = np.empty((0, spec.num_actions, spec.max_active), dtype=np.int32)
        self.raw_rows_value = np.empty((0, spec.num_actions, spec.max_active), dtype=np.float64)
        # packets
        self.packet_ids: dict[bytes, int] = {}
        self.packet_index: list[np.ndarray] = []
        self.packet_features: list[np.ndarray] = []
        self.packet_policy: list[np.ndarray] = []
        # stored steps (one row per time index, the final state of each episode included)
        self.packet = np.empty(0, dtype=np.int64)
        self.hashes = np.empty((0, 8), dtype=np.uint64)
        self.action = np.empty(0, dtype=np.int64)
        self.reward = np.empty(0, dtype=np.float64)
        self.discount = np.empty(0, dtype=np.float64)
        self.has_next = np.empty(0, dtype=bool)
        self.future = np.empty((0, 4), dtype=np.uint64)
        self.first = np.empty(0, dtype=bool)  # the step starts a run
        self.tick = np.empty(0, dtype=np.int64)  # time index within the episode
        self.episodes: list[tuple[int, int, bool]] = []  # (first stored row, rows, terminated)
        self.cap: int | None = None  # shortest length of an episode cut by the time limit
        self.window = window_for(None)
        self.splits: list[tuple[np.ndarray, ...]] = []
        self.built_at = 0
        self.leaf_ids: dict[int, int] = {}
        self.state_packet = np.empty(0, dtype=np.int64)  # the packet of each model state

    def _packet_of(self, index: np.ndarray, values: np.ndarray, policy: np.ndarray | None,
                   behavior: np.ndarray | None, cell: int = -1) -> int:
        """The packet id of a row once the exogenous features are removed (registering it if new)."""
        if self.drop.size:
            gone = self.dropped[index] & (values != 0.0)
            if gone.any():
                index, values = np.where(gone, 0, index).astype(index.dtype), np.where(gone, 0.0, values)
                # canonical order: kept entries by index, then the zeros, so that rows which differ
                # only in dropped entries give the same packet wherever those entries sat
                order = np.argsort(np.where(values != 0.0, index.astype(np.int64), np.iinfo(np.int64).max), axis=-1,
                                   kind="stable")
                index = np.take_along_axis(index, order, axis=-1)
                values = np.take_along_axis(values, order, axis=-1)
        key = index.tobytes() + values.tobytes()
        if self.evaluation:
            key += policy.tobytes() + behavior.tobytes()
        if cell >= 0:  # a denoised row: the cell, not its stored row, identifies the packet
            key += b"cell" + cell.to_bytes(8, "little")
        known = self.packet_ids.get(key)
        if known is None:
            known = self.packet_ids[key] = len(self.packet_index)
            self.packet_index.append(index)
            self.packet_features.append(values)
            if self.evaluation:
                self.packet_policy.append(policy)
        return known

    def _packets(self, episode: Episode) -> tuple[np.ndarray, np.ndarray]:
        """Raw row ids and packet ids of an episode's steps (-1 for a terminal final state)."""
        index, values, policy, behavior = (episode.feature_index, episode.feature_value, episode.target_probs,
                                           episode.behavior_probs)
        raw = np.full(index.shape[0], -1, dtype=np.int64)
        end = len(raw) - int(episode.discounts[-1] == 0)
        exact = [index[t].tobytes() + (policy[t].tobytes() + behavior[t].tobytes() if self.evaluation else b"")
                 for t in range(end)]
        clusters = None
        if self.denoiser.enabled and end:
            clusters = self.denoiser.assign(exact, values[:end].reshape(end, -1))
        for tick in range(end):
            if clusters is None:
                key, row, cluster = exact[tick] + values[tick].tobytes(), values[tick], -1
            else:
                cluster = int(clusters[tick])
                key = exact[tick] + b"cluster" + cluster.to_bytes(8, "little")
                row = self.denoiser.leaders[cluster].reshape(values[tick].shape)
            known = self.raw_ids.get(key)
            if known is None:
                known = self.raw_ids[key] = len(self.raw_index)
                self.raw_index.append(index[tick])
                self.raw_features.append(row)
                self.raw_target.append(policy[tick] if self.evaluation else None)
                self.raw_behavior.append(behavior[tick])
                self.raw_cluster.append(cluster)
                self.raw_packet.append(self._packet_of(index[tick], row, self.raw_target[-1], behavior[tick], cluster))
            raw[tick] = known
        packet_of = np.asarray(self.raw_packet, dtype=np.int64)
        return raw, np.where(raw >= 0, packet_of[np.maximum(raw, 0)], -1)

    def _repacket(self) -> None:
        """Recompute every raw row's packet and every stored step's history after ``drop`` changed."""
        self.packet_ids, self.packet_index, self.packet_features, self.packet_policy = {}, [], [], []
        self.raw_packet = [self._packet_of(self.raw_index[r], self.raw_features[r], self.raw_target[r],
                                           self.raw_behavior[r], self.raw_cluster[r])
                           for r in range(len(self.raw_index))]
        packet_of = np.asarray(self.raw_packet, dtype=np.int64)
        self.packet = np.where(self.raw >= 0, packet_of[np.maximum(self.raw, 0)], -1)
        for first, rows, terminated in self.episodes:
            packets = self.packet[first:first + rows]
            self.hashes[first:first + rows] = prefix_hashes(run_history(packets))
            self.future[first:first + rows] = future_hashes(packets, terminated, self.window)
            self.first[first:first + rows] = np.r_[True, packets[1:] != packets[:-1]]

    def _states(self, leaf: np.ndarray, packet: np.ndarray) -> np.ndarray:
        """Model-state ids of leaf hashes, registering new ones with their packet's features."""
        out = np.full(len(leaf), -1, dtype=np.int64)
        valid = packet >= 0
        unique, first = np.unique(leaf[valid], return_index=True)
        new = [(int(h), int(packet[valid][i])) for h, i in zip(unique, first) if int(h) not in self.leaf_ids]
        if new:
            base = self.model.size
            for offset, (h, _) in enumerate(new):
                self.leaf_ids[h] = base + offset
            pk = np.array([p for _, p in new])
            self.state_packet = np.concatenate([self.state_packet, pk])
            self.model.register(np.array(self.packet_index)[pk], np.array(self.packet_features)[pk],
                                np.array(self.packet_policy)[pk] if self.evaluation else None)
        lookup = np.fromiter((self.leaf_ids[int(h)] for h in leaf[valid]), np.int64, int(valid.sum()))
        out[valid] = lookup
        return out

    def _count(self, first: int) -> None:
        """Add the transitions of stored steps from ``first`` on to the model."""
        leaf = leaves(self.hashes[first:], self.splits)
        state = self._states(leaf, self.packet[first:])
        step = np.flatnonzero(self.has_next[first:] & (state >= 0))
        nxt = state[step + 1]
        action = self.action[first:][step]
        self.model.add(state[step], action, nxt, self.reward[first:][step], self.discount[first:][step])
        keys = (state[step] * max(1, len(self.raw_index)) + self.raw[first:][step]) * self.spec.num_actions + action
        keys = np.concatenate([self._decoded_keys(), keys])
        counts = np.concatenate([self.readout_counts, np.ones(step.size)])
        self.readout_keys, inverse = np.unique(keys, return_inverse=True)
        self.readout_counts = np.bincount(inverse, weights=counts)
        self.readout_rows = max(1, len(self.raw_index))

    def _decoded_keys(self) -> np.ndarray:
        """Stored readout keys re-encoded for the current number of raw rows."""
        if not self.readout_keys.size or self.readout_rows == max(1, len(self.raw_index)):
            return self.readout_keys
        state, rest = np.divmod(self.readout_keys, self.readout_rows * self.spec.num_actions)
        return state * max(1, len(self.raw_index)) * self.spec.num_actions + rest

    def _state_of(self, rows: np.ndarray) -> np.ndarray:
        """Current model state of each stored step in ``rows`` (-1 if it has none)."""
        leaf = leaves(self.hashes[rows], self.splits)
        return np.fromiter((self.leaf_ids.get(int(h), -1) for h in leaf), np.int64, rows.size)

    def _carry_steps(self, rows: np.ndarray, before: np.ndarray, value: np.ndarray) -> np.ndarray:
        """Warm start after a change of D: each new state takes the mean old value of its steps."""
        warm = np.zeros(self.model.size, dtype=np.float64)
        if not value.size or not rows.size:
            return warm
        after = self._state_of(rows)
        keep = (before >= 0) & (before < value.size) & (after >= 0)
        total = np.bincount(after[keep], weights=value[before[keep]], minlength=self.model.size)
        count = np.bincount(after[keep], minlength=self.model.size)
        np.divide(total, count, out=warm, where=count > 0)
        return warm

    def _carry(self, end: int, splits: list[tuple[np.ndarray, ...]], ids: dict[int, int], value: np.ndarray) -> np.ndarray:
        """Warm start after a rebuild: each new state takes the old value of the old state it refines."""
        rows = np.flatnonzero(self.packet[:end] >= 0)
        warm = np.zeros(self.model.size, dtype=np.float64)
        if not value.size or not rows.size:
            return warm
        pairs = np.unique(np.stack([leaves(self.hashes[rows], splits), leaves(self.hashes[rows], self.splits)]),
                          axis=1)
        old = np.fromiter((ids.get(int(h), -1) for h in pairs[0]), np.int64, pairs.shape[1])
        new = np.fromiter((self.leaf_ids[int(h)] for h in pairs[1]), np.int64, pairs.shape[1])
        keep = (old >= 0) & (old < value.size)
        warm[new[keep]] = value[old[keep]]
        return warm

    def update(self, episodes: Sequence[Episode]) -> None:
        self.detector.add(episodes)
        self._calibrate(episodes)
        if not self.ingest(episodes):
            return
        reward, continuation = self.model.estimate(self.reward_regularization)
        policy = self.model.policy[:self.model.size] if self.model.evaluation else None
        self.value, labels = plan(reward, continuation, policy, self.value, self.one_backup)
        state, rest = np.divmod(self.readout_keys, self.readout_rows * self.spec.num_actions)
        raw, action = np.divmod(rest, self.spec.num_actions)
        weights = self.readout_counts
        if policy is None:
            weights = weights / (weights + 1.0)
        known = self.raw_rows_index.shape[0]
        if known < len(self.raw_index):
            self.raw_rows_index = np.concatenate([self.raw_rows_index, np.stack(self.raw_index[known:])])
            self.raw_rows_value = np.concatenate([self.raw_rows_value, np.stack(self.raw_features[known:])])
        if self.denoiser.enabled:  # the readout regresses on each cluster's mean row
            clustered = np.flatnonzero(np.asarray(self.raw_cluster) >= 0)
            for r in clustered.tolist():
                self.raw_rows_value[r] = self.denoiser.mean(self.raw_cluster[r]).reshape(self.raw_rows_value.shape[1:])
        index, value = self.raw_rows_index[raw, action], self.raw_rows_value[raw, action]
        self.theta = fit(index, value, weights, labels[state, action], self.theta)

    def _calibrate(self, episodes: Sequence[Episode]) -> None:
        """Let the denoiser decide, from the live rows seen so far, whether rows carry noise."""
        if self.denoiser.decided:
            return
        for episode in episodes:
            end = len(episode.feature_index) - int(bool(episode.actions.size) and episode.discounts[-1] == 0)
            for t in range(end if episode.actions.size else 0):
                exact = episode.feature_index[t].tobytes()
                if self.evaluation:
                    exact += episode.target_probs[t].tobytes() + episode.behavior_probs[t].tobytes()
                self.denoiser.pending.append((exact, episode.feature_value[t].reshape(-1).copy()))
        pending = self.denoiser.pending
        if self.denoiser.calibrate([e for e, _ in pending], [r for _, r in pending]):
            self.denoiser.pending = []
        elif len(pending) >= CALIBRATION_SAMPLE:  # no pair to compare: start a new window
            self.denoiser.pending = []

    def ingest(self, episodes: Sequence[Episode]) -> bool:
        """Store the episodes and update the memory tree and model counts; False if nothing was new."""
        start = len(self.packet)
        parts = []
        row = start
        for episode in episodes:
            if not episode.actions.size:
                continue
            terminated = bool(episode.discounts[-1] == 0)
            if not terminated:
                self.cap = episode.length if self.cap is None else min(self.cap, episode.length)
        window = window_for(self.cap)
        if window != self.window:  # a shorter time limit appeared: recompute the stored outcomes
            self.window = window
            for first, rows, terminated in self.episodes:
                packets = self.packet[first:first + rows]
                self.future[first:first + rows] = future_hashes(np.where(packets >= 0, packets, -1), terminated,
                                                                window)
        for episode in episodes:
            if not episode.actions.size:
                continue
            terminated = bool(episode.discounts[-1] == 0)
            raw, packets = self._packets(episode)
            T = episode.length
            self.episodes.append((row, T + 1, terminated))
            row += T + 1
            history = run_history(np.where(packets >= 0, packets, -1))
            parts.append((packets, prefix_hashes(history), np.append(episode.actions, 0),
                          np.append(episode.rewards, 0.0), np.append(episode.discounts, 0.0),
                          np.arange(T + 1) < T,
                          future_hashes(np.where(packets >= 0, packets, -1), terminated, self.window),
                          np.r_[True, packets[1:] != packets[:-1]], np.arange(T + 1), raw))
        if not parts:
            return False
        self.packet = np.concatenate([self.packet, *[p[0] for p in parts]])
        self.hashes = np.concatenate([self.hashes, *[p[1] for p in parts]])
        self.action = np.concatenate([self.action, *[p[2] for p in parts]])
        self.reward = np.concatenate([self.reward, *[p[3] for p in parts]])
        self.discount = np.concatenate([self.discount, *[p[4] for p in parts]])
        self.has_next = np.concatenate([self.has_next, *[p[5] for p in parts]])
        self.future = np.concatenate([self.future, *[p[6] for p in parts]])
        self.first = np.concatenate([self.first, *[p[7] for p in parts]])
        self.tick = np.concatenate([self.tick, *[p[8] for p in parts]])
        self.raw = np.concatenate([self.raw, *[p[9] for p in parts]])
        if len(self.packet) >= REBUILD_GROWTH * self.built_at:
            drop = self.detector.decide()
            if not np.array_equal(drop, self.drop):
                self.drop = drop
                self.dropped = np.zeros(len(self.theta), dtype=bool)
                self.dropped[drop] = True
                # packet IDs change, so carry values through the stored steps instead of the tree
                rows = np.flatnonzero(self.packet[:start] >= 0)
                carried = (rows, self._state_of(rows), self.value)
                self._repacket()
            else:
                carried = None
            counted = self.has_next & (self.packet >= 0)
            old_splits, old_ids = self.splits, self.leaf_ids
            keep = eligible(self.tick, self.cap, self.window)
            self.splits = grow(self.hashes, outcomes(self.future, self.action, keep), counted, self.action,
                               self.reward, self.first)
            self.built_at = len(self.packet)
            self.model = EmpiricalModel(self.spec, self.evaluation)
            self.leaf_ids = {}
            self.state_packet = np.empty(0, dtype=np.int64)
            self.readout_keys = np.empty(0, dtype=np.int64)
            self.readout_counts = np.empty(0, dtype=np.float64)
            self._count(0)
            if carried is None:
                self.value = self._carry(start, old_splits, old_ids, self.value)
            else:
                self.value = self._carry_steps(*carried)
        else:
            self._count(start)
        return True

    def q_values(self, feature_index: np.ndarray, feature_value: np.ndarray) -> np.ndarray:
        return np.einsum("...k,...k->...", self.theta[feature_index], feature_value,
                         dtype=np.float64)


def make_learner(spec: EnvSpec, mode: Literal["evaluation", "control"]) -> Learner:
    """The same configuration for all seeds; inputs are just the spec and episodes."""
    return Learner(spec, mode)
