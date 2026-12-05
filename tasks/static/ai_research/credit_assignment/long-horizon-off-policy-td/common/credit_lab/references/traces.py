"""Online semi-gradient learners with per-decision or trajectory-aware traces.

Each learner applies the backward view of a multi-step off-policy operator
with linear features: theta += alpha * delta_t * e_t. Per-decision rules
(Q(lambda), Tree-backup, Retrace, truncated importance sampling) use the
trace recursion e_t = gamma_{t-1} c_t e_{t-1} + phi_t. RBIS weighs every
earlier step with its own trajectory-aware coefficient.

These are semi-gradient methods: they are not guaranteed to converge with
general linear features off-policy.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np

from ..types import EnvSpec, Episode, Mode
from .common import LinearLearner, q_row, ratio, step_target, td_error

TraceRule = Callable[[float, float, float], float]
"""Maps (lambda, rho_t, pi(a_t | x_t)) to the trace coefficient c_t."""


def q_lambda_rule(lam: float, rho: float, pi_a: float) -> float:
    """Harutyunyan et al. (2016) Q(lambda): c = lambda, no correction."""
    return lam


def tree_backup_rule(lam: float, rho: float, pi_a: float) -> float:
    """Precup et al. (2000) Tree-backup: c = lambda * pi(a_t | x_t)."""
    return lam * pi_a


def retrace_rule(lam: float, rho: float, pi_a: float) -> float:
    """Munos et al. (2016) Retrace: c = lambda * min(1, rho)."""
    return lam * min(1.0, rho)


def truncated_is_rule(clip: float) -> TraceRule:
    """Truncated importance sampling: c = lambda * min(clip, rho).

    Args:
        clip: Truncation level; ``inf`` gives plain per-decision importance
            sampling.

    Returns:
        A trace rule.
    """
    def rule(lam: float, rho: float, pi_a: float) -> float:
        return lam * min(clip, rho)
    return rule


@dataclass(frozen=True)
class TraceConfig:
    """Settings for per-decision trace learners.

    Attributes:
        alpha: Step size.
        lam: Trace parameter lambda in [0, 1].
    """

    alpha: float = 0.1
    lam: float = 0.9


class PerDecisionTraceLearner(LinearLearner):
    """Online backward-view learner for a per-decision trace rule."""

    def __init__(self, spec: EnvSpec, mode: Mode, config: TraceConfig, rule: TraceRule) -> None:
        """Create the learner.

        Args:
            spec: Instance specification.
            mode: ``"evaluation"`` or ``"control"``.
            config: Step size and lambda.
            rule: Trace coefficient rule.
        """
        super().__init__(spec.feature_dim, mode)
        self.alpha = config.alpha
        self.lam = config.lam
        self.rule = rule

    def update(self, episodes: Sequence[Episode]) -> None:
        """Apply online updates along each episode in order."""
        for ep in episodes:
            trace = np.zeros_like(self.theta)
            for t in range(ep.length):
                a = ep.actions[t]
                if t > 0:
                    pi_t = step_target(ep, t, q_row(ep, t, self.theta), self.mode)
                    c = self.rule(self.lam, ratio(ep, t, pi_t), float(pi_t[a]))
                    trace *= ep.discounts[t - 1] * c
                np.add.at(trace, ep.feature_index[t, a], ep.feature_value[t, a])
                delta, _ = td_error(ep, t, self.theta, self.mode)
                self.theta += self.alpha * delta * trace


@dataclass(frozen=True)
class RBISConfig:
    """Settings for RBIS.

    Attributes:
        alpha: Step size.
        lam: Recency bound lambda in [0, 1].
        min_weight: Earlier steps whose weight drops below this are forgotten.
    """

    alpha: float = 0.1
    lam: float = 0.9
    min_weight: float = 1e-4


class RBISLearner(LinearLearner):
    """Recency-bounded importance sampling (Daley et al., ICML 2023).

    The TD error at step t updates every earlier pair (x_i, a_i) with weight
    (prod_{s=i}^{t-1} gamma_s) * min(lambda^{t-i}, prod_{s=i+1}^{t} rho_s).
    The product of ratios may exceed one after earlier cuts, as long as it
    stays below the recency bound. Steps whose weight falls below
    ``min_weight`` are dropped from the window.
    """

    def __init__(self, spec: EnvSpec, mode: Mode, config: RBISConfig) -> None:
        """Create the learner for ``spec`` in ``mode`` with ``config``."""
        super().__init__(spec.feature_dim, mode)
        self.alpha = config.alpha
        self.log_lam = np.log(max(config.lam, 1e-300))
        self.log_min = np.log(config.min_weight)

    def update(self, episodes: Sequence[Episode]) -> None:
        """Apply online updates along each episode in order."""
        for ep in episodes:
            idx: list[np.ndarray] = []
            val: list[np.ndarray] = []
            log_disc = np.zeros(0)
            log_rho = np.zeros(0)
            age = np.zeros(0)
            for t in range(ep.length):
                a = ep.actions[t]
                if t > 0:
                    pi_t = step_target(ep, t, q_row(ep, t, self.theta), self.mode)
                    rho = ratio(ep, t, pi_t)
                    log_rho = log_rho + (np.log(rho) if rho > 0 else -np.inf)
                    log_disc = log_disc + np.log(max(ep.discounts[t - 1], 1e-300))
                    age = age + 1
                idx.append(ep.feature_index[t, a])
                val.append(ep.feature_value[t, a])
                log_disc = np.append(log_disc, 0.0)
                log_rho = np.append(log_rho, 0.0)
                age = np.append(age, 0.0)
                log_w = log_disc + np.minimum(age * self.log_lam, log_rho)
                keep = log_w >= self.log_min
                if not keep.all():
                    idx = [x for x, k in zip(idx, keep) if k]
                    val = [x for x, k in zip(val, keep) if k]
                    log_disc, log_rho, age, log_w = log_disc[keep], log_rho[keep], age[keep], log_w[keep]
                if not idx:
                    continue
                delta, _ = td_error(ep, t, self.theta, self.mode)
                weights = np.exp(log_w)
                np.add.at(self.theta, np.concatenate(idx),
                          self.alpha * delta * (weights[:, None] * np.stack(val)).reshape(-1))
