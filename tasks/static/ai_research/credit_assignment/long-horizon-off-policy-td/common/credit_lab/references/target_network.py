"""Batch learner with a target network and Retrace(lambda) targets."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from ..exact import greedy
from ..types import EnvSpec, Episode, Mode, sparse_dot


@dataclass(frozen=True)
class TargetNetworkConfig:
    """Settings for the target-network learner.

    Attributes:
        alpha: Step size of each preconditioned gradient step. Each feature's
            gradient is divided by the sum of its squared values in the
            batch, so with one-hot features alpha = 1 moves a state to the
            mean of its targets.
        lam: Retrace lambda for the targets.
        epochs: Gradient steps per batch.
        sync_every: Batches between copies of theta into the target weights.
        ridge: L2 regularization strength toward zero (Zhang et al., 2021).
    """

    alpha: float = 0.5
    lam: float = 0.9
    epochs: int = 10
    sync_every: int = 4
    ridge: float = 1e-4


def retrace_targets(ep: Episode, theta_target: np.ndarray, lam: float, mode: Mode) -> np.ndarray:
    """Forward-view Retrace(lambda) targets for every step, from fixed weights.

    G_t = Q(x_t, a_t) + A_t, with A_t = delta_t + gamma_t c_{t+1} A_{t+1},
    computed with ``theta_target`` throughout.

    Args:
        ep: The episode.
        theta_target: Fixed target weights.
        lam: Retrace lambda.
        mode: Learning mode; control uses the greedy policy of the target
            weights.

    Returns:
        ``(T,)`` targets for Q(x_t, a_t).
    """
    q = sparse_dot(ep.feature_index, ep.feature_value, theta_target)
    pi = ep.target_probs if mode == "evaluation" else greedy(q)
    assert pi is not None
    T = ep.length
    steps = np.arange(T)
    q_sa = q[steps, ep.actions]
    delta = ep.rewards + ep.discounts * (pi[1:] * q[1:]).sum(1) - q_sa
    rho = pi[steps, ep.actions] / ep.behavior_probs[steps, ep.actions]
    c = lam * np.minimum(1.0, rho)
    adv = np.zeros(T)
    running = 0.0
    for t in range(T - 1, -1, -1):
        running = delta[t] + (ep.discounts[t] * c[t + 1] * running if t + 1 < T else 0.0)
        adv[t] = running
    return q_sa + adv


class TargetNetworkLearner:
    """Regress onto Retrace targets from periodically synchronized weights."""

    def __init__(self, spec: EnvSpec, mode: Mode, config: TargetNetworkConfig) -> None:
        """Create the learner for ``spec`` in ``mode`` with ``config``."""
        self.theta = np.zeros(spec.feature_dim)
        self.theta_target = self.theta.copy()
        self.mode = mode
        self.config = config
        self.batches = 0

    def update(self, episodes: Sequence[Episode]) -> None:
        """Compute targets with the target weights, then take gradient steps."""
        cfg = self.config
        idx = np.concatenate([ep.feature_index[np.arange(ep.length), ep.actions] for ep in episodes])
        val = np.concatenate([ep.feature_value[np.arange(ep.length), ep.actions] for ep in episodes])
        targets = np.concatenate([retrace_targets(ep, self.theta_target, cfg.lam, self.mode)
                                  for ep in episodes])
        scale = np.zeros_like(self.theta)
        np.add.at(scale, idx.reshape(-1), (val**2).reshape(-1))
        touched = scale > 0
        for _ in range(cfg.epochs):
            err = targets - sparse_dot(idx, val, self.theta)
            grad = np.zeros_like(self.theta)
            np.add.at(grad, idx.reshape(-1), (err[:, None] * val).reshape(-1))
            step = np.zeros_like(self.theta)
            step[touched] = grad[touched] / scale[touched]
            self.theta += cfg.alpha * step - cfg.alpha * cfg.ridge * self.theta
        self.batches += 1
        if self.batches % cfg.sync_every == 0:
            self.theta_target = self.theta.copy()

    def q_values(self, feature_index: np.ndarray, feature_value: np.ndarray) -> np.ndarray:
        """Return phi . theta for sparse features of shape (..., A, k)."""
        return sparse_dot(feature_index, feature_value, self.theta)
