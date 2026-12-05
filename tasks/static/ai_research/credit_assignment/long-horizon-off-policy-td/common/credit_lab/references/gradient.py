"""Gradient-TD and emphatic-TD learners for action values.

GQ(lambda) follows Maei and Sutton (2010). With lambda = 0 it is TDC for
action values. Emphatic Q(lambda) adapts the emphatic TD(lambda) of Sutton,
Mahmood and White (2016) to action values with an expected bootstrap; it is
this library's adaptation, not a published algorithm.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from ..types import EnvSpec, Episode, Mode, sparse_dot
from .common import (
    LinearLearner,
    expected_features,
    q_row,
    ratio,
    step_target,
    td_error,
)


@dataclass(frozen=True)
class GQConfig:
    """Settings for GQ(lambda).

    Attributes:
        alpha: Main step size.
        beta: Secondary step size, for the weights that estimate the
            expected TD update.
        lam: Trace parameter.
    """

    alpha: float = 0.05
    beta: float = 0.05
    lam: float = 0.5


class GQLearner(LinearLearner):
    """GQ(lambda): gradient-corrected off-policy TD for action values.

    Per step: delta_t as in expected-target TD,
    e_t = phi_t + gamma_{t-1} lambda rho_t e_{t-1},
    theta += alpha (delta_t e_t - gamma_t (1 - lambda) (w . e_t) phi-bar_{t+1}),
    w += beta (delta_t e_t - (w . phi_t) phi_t).
    Converges with linear features under standard step-size conditions.
    """

    def __init__(self, spec: EnvSpec, mode: Mode, config: GQConfig) -> None:
        """Create the learner for ``spec`` in ``mode`` with ``config``."""
        super().__init__(spec.feature_dim, mode)
        self.w = np.zeros(spec.feature_dim)
        self.config = config

    def update(self, episodes: Sequence[Episode]) -> None:
        """Apply online updates along each episode in order."""
        cfg = self.config
        for ep in episodes:
            trace = np.zeros_like(self.theta)
            for t in range(ep.length):
                a = ep.actions[t]
                idx, val = ep.feature_index[t, a], ep.feature_value[t, a]
                if t > 0:
                    pi_t = step_target(ep, t, q_row(ep, t, self.theta), self.mode)
                    trace *= ep.discounts[t - 1] * cfg.lam * ratio(ep, t, pi_t)
                np.add.at(trace, idx, val)
                delta, pi_next = td_error(ep, t, self.theta, self.mode)
                w_dot_e = float(self.w @ trace)
                w_dot_phi = float(sparse_dot(idx, val, self.w))
                self.theta += cfg.alpha * delta * trace
                bar_idx, bar_val = expected_features(ep, t + 1, pi_next)
                np.add.at(self.theta, bar_idx,
                          -cfg.alpha * ep.discounts[t] * (1 - cfg.lam) * w_dot_e * bar_val)
                self.w += cfg.beta * delta * trace
                np.add.at(self.w, idx, -cfg.beta * w_dot_phi * val)


@dataclass(frozen=True)
class EmphaticConfig:
    """Settings for emphatic Q(lambda).

    Attributes:
        alpha: Step size.
        lam: Trace parameter.
        max_followon: Cap on the follow-on trace, to bound its variance;
            ``inf`` disables the cap.
    """

    alpha: float = 0.01
    lam: float = 0.5
    max_followon: float = float("inf")


class EmphaticLearner(LinearLearner):
    """Emphatic Q(lambda) with unit interest.

    Per step: F_t = 1 + gamma_{t-1} rho_t F_{t-1},
    M_t = lambda + (1 - lambda) F_t,
    e_t = gamma_{t-1} lambda rho_t e_{t-1} + M_t phi_t,
    theta += alpha delta_t e_t.
    Here rho_t is the ratio of the action at step t, since action values
    condition on it.
    """

    def __init__(self, spec: EnvSpec, mode: Mode, config: EmphaticConfig) -> None:
        """Create the learner for ``spec`` in ``mode`` with ``config``."""
        super().__init__(spec.feature_dim, mode)
        self.config = config

    def update(self, episodes: Sequence[Episode]) -> None:
        """Apply online updates along each episode in order."""
        cfg = self.config
        for ep in episodes:
            trace = np.zeros_like(self.theta)
            followon = 0.0
            for t in range(ep.length):
                a = ep.actions[t]
                rho = 1.0
                if t > 0:
                    pi_t = step_target(ep, t, q_row(ep, t, self.theta), self.mode)
                    rho = ratio(ep, t, pi_t)
                    trace *= ep.discounts[t - 1] * cfg.lam * rho
                    followon = min(1.0 + ep.discounts[t - 1] * rho * followon, cfg.max_followon)
                else:
                    followon = 1.0
                emphasis = cfg.lam + (1 - cfg.lam) * followon
                np.add.at(trace, ep.feature_index[t, a], emphasis * ep.feature_value[t, a])
                delta, _ = td_error(ep, t, self.theta, self.mode)
                self.theta += cfg.alpha * delta * trace
