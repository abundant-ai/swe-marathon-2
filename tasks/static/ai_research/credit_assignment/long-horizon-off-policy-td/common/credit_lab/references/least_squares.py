"""Off-policy LSTD(lambda) for action values."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from ..types import EnvSpec, Episode, Mode
from .common import LinearLearner, expected_features, q_row, ratio, step_target

MAX_DIM = 4096


@dataclass(frozen=True)
class LSTDConfig:
    """Settings for off-policy LSTD(lambda).

    Attributes:
        lam: Trace parameter.
        ridge: Regularization added to the diagonal before solving.
        retrace: Use Retrace coefficients lambda * min(1, rho) instead of
            lambda * rho in the trace.
    """

    lam: float = 0.5
    ridge: float = 1e-6
    retrace: bool = False


class LSTDLearner(LinearLearner):
    """Off-policy LSTD(lambda): accumulate A and b over all data, then solve.

    A = sum_t e_t (phi_t - gamma_t phi-bar_{t+1})^T, b = sum_t e_t r_t, with
    e_t = phi_t + gamma_{t-1} c_t e_{t-1}. After each batch,
    theta = (A + ridge * n * I)^{-1} b, where n is the number of transitions
    seen. In control, the bootstrap target uses the greedy policy of the
    weights at the time each transition is accumulated. Memory and time are
    quadratic and cubic in d, so this learner is limited to d <= 4096.
    """

    def __init__(self, spec: EnvSpec, mode: Mode, config: LSTDConfig) -> None:
        """Create the learner.

        Raises:
            ValueError: The feature dimension exceeds 4096.
        """
        if spec.feature_dim > MAX_DIM:
            raise ValueError("LSTD is limited to feature_dim <= 4096")
        super().__init__(spec.feature_dim, mode)
        self.A = np.zeros((spec.feature_dim, spec.feature_dim))
        self.b = np.zeros(spec.feature_dim)
        self.count = 0
        self.config = config

    def update(self, episodes: Sequence[Episode]) -> None:
        """Accumulate statistics from the batch and re-solve for theta."""
        cfg = self.config
        for ep in episodes:
            trace = np.zeros_like(self.theta)
            for t in range(ep.length):
                a = ep.actions[t]
                if t > 0:
                    pi_t = step_target(ep, t, q_row(ep, t, self.theta), self.mode)
                    rho = ratio(ep, t, pi_t)
                    trace *= ep.discounts[t - 1] * cfg.lam * (min(1.0, rho) if cfg.retrace else rho)
                np.add.at(trace, ep.feature_index[t, a], ep.feature_value[t, a])
                pi_next = step_target(ep, t + 1, q_row(ep, t + 1, self.theta), self.mode)
                bar_idx, bar_val = expected_features(ep, t + 1, pi_next)
                diff = np.zeros_like(self.theta)
                np.add.at(diff, ep.feature_index[t, a], ep.feature_value[t, a])
                np.add.at(diff, bar_idx, -ep.discounts[t] * bar_val)
                cols = np.flatnonzero(diff)
                self.A[:, cols] += np.outer(trace, diff[cols])
                self.b += trace * ep.rewards[t]
                self.count += 1
        system = self.A + cfg.ridge * max(self.count, 1) * np.eye(self.A.shape[0])
        self.theta = np.linalg.solve(system, self.b)
