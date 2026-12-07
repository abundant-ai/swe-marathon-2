"""Empirical Bellman Distillation (EBD), the single configuration used by the factory."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Literal

import numpy as np

from .model import EpisodeModel
from .planning import action_model, action_values, plan, policy_system, rewards
from .projection import fit

if TYPE_CHECKING:
    from credit_lab.types import EnvSpec, Episode


class Learner:
    """All state is per instance; update only consumes the supplied episodes."""

    def __init__(self, spec: EnvSpec, mode: Literal["evaluation", "control"], *,
                 pool: bool = True, denoise: bool = True, impute: bool = True,
                 stratify: bool = True, planning_sweeps: int | None = None) -> None:
        if mode not in ("evaluation", "control"):
            raise ValueError(f"unknown mode: {mode!r}")
        self.theta = np.zeros(spec.feature_dim, dtype=np.float64)
        self.mode = mode
        self.model = EpisodeModel(spec.num_actions, spec.max_active, spec.feature_dim,
                                  mode == "evaluation")
        self._warm = np.empty(0, dtype=np.float64)
        self._pool = pool
        self._denoise = denoise
        self._impute = impute
        self._stratify = stratify
        self._planning_sweeps = planning_sweeps

    def update(self, episodes: Sequence[Episode]) -> None:
        model = self.model
        if not model.add(episodes):
            return
        sweeps = 32 if self._planning_sweeps is None else self._planning_sweeps
        factor = self._planning_sweeps is None
        if self.mode == "evaluation":
            policy = model.policy
            warm = np.zeros(model.states)
            warm[:self._warm.size] = self._warm
        else:
            old_values = self.q_values(model.index, model.value)
            policy = np.zeros_like(old_values)
            policy[np.arange(model.states), np.argmax(old_values, axis=1)] = 1.0
            warm = old_values.max(axis=1)
            sweeps -= 1

        reward = rewards(model.count, model.reward_sum, model.reward_squares,
                         model.edges, model.actions, model.terminal_reward_sum,
                         model.terminal_reward_squares, pool=self._pool, denoise=self._denoise,
                         stratify=self._stratify)
        kernel, policy = action_model(model.edges, model.count, model.actions, policy,
                                      impute=self._impute)
        policy_kernel, rhs = policy_system(kernel, reward, policy)
        values = plan(policy_kernel, rhs, warm, sweeps=sweeps, factor=factor)
        if self.mode == "evaluation":
            self._warm = values
        target = action_values(kernel, reward, values, model.count, model.actions,
                               impute=self._impute)
        self.theta = fit(model.features, model.feature_scale, model.index, model.value,
                         model.count, target, self.theta)

    def q_values(self, feature_index: np.ndarray, feature_value: np.ndarray) -> np.ndarray:
        """Pure sparse dot product, including repeated indices and unused slots."""
        return np.einsum("...j,...j->...", self.theta[feature_index], feature_value,
                         dtype=np.float64)
