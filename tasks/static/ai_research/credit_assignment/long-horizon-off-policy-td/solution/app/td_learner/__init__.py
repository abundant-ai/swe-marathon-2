"""Observable-model resolvent targets for off-policy linear value learning."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Literal

import numpy as np

from .model import EmpiricalModel
from .planning import plan
from .projection import fit

if TYPE_CHECKING:
    from credit_lab.types import Episode, EnvSpec

__all__ = ["Learner", "make_learner"]


class Learner:
    """Plan from cumulative one-step statistics; expose only a linear readout."""

    def __init__(self, spec: EnvSpec, mode: Literal["evaluation", "control"]):
        if mode not in ("evaluation", "control"):
            raise ValueError(f"unsupported mode: {mode!r}")
        self.model = EmpiricalModel(spec, mode == "evaluation")
        self.theta = np.zeros(spec.feature_dim, dtype=np.float64)
        self.value = np.empty(0, dtype=np.float64)
        self.reward_regularization = True
        self.one_backup = False

    def update(self, episodes: Sequence[Episode]) -> None:
        if not self.model.add(episodes):
            return
        reward, continuation = self.model.estimate(self.reward_regularization)
        policy = self.model.policy[:self.model.size] if self.model.evaluation else None
        self.value, labels = plan(reward, continuation, policy, self.value, self.one_backup)
        rows = np.flatnonzero(self.model.count[:reward.size])
        weights = self.model.count[rows]
        if policy is None:
            weights = weights / (weights + 1.0)
        index = self.model.index.reshape(-1, self.model.slots)[rows]
        value = self.model.features.reshape(-1, self.model.slots)[rows]
        self.theta = fit(index, value, weights, labels.ravel()[rows], self.theta)

    def q_values(self, feature_index: np.ndarray, feature_value: np.ndarray) -> np.ndarray:
        return np.einsum("...k,...k->...", self.theta[feature_index], feature_value,
                         dtype=np.float64)


def make_learner(spec: EnvSpec, mode: Literal["evaluation", "control"]) -> Learner:
    """The same configuration for all seeds; inputs are just the spec and episodes."""
    return Learner(spec, mode)
