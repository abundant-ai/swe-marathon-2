"""Bookkeeping: weights, step-size normalization, and the loop over steps."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from credit_lab.types import EnvSpec, Episode

from .episode import expected_next, greedy, localize
from .lstd import episode_statistics, solve
from .rule import tdc_step, trace_decay


@dataclass(frozen=True)
class Config:
    """One fixed configuration for every instance.

    Step sizes are divided by the squared feature norm seen in the first batch, so the same values
    apply to one-hot, tile, random, and counterexample features. The least-squares solve uses the
    relative regularization ``eta / n`` after the n-th batch (``eta_schedule="vanishing"``), so its
    bias vanishes; ``"fixed"`` keeps ``eta`` and exists for the ablation.
    """

    lam: float = 0.8
    alpha: float = 0.5
    beta: float = 2.0
    reg: float = 0.0
    max_ls_dim: int = 2560
    eta: float = 1e-8
    refinements: int = 4
    eta_schedule: str = "vanishing"


class GTBLearner:
    """Tree-backup(lam) with linear features.

    In evaluation mode with d <= ``max_ls_dim`` the learner solves the regularized least-squares
    problem for the tree-backup fixed point from running averages (LSTD-TB). Otherwise, and always
    in control, it runs gradient tree-backup in TDC form.
    """

    def __init__(self, spec: EnvSpec, mode: str, config: Config | None = None) -> None:
        config = config or Config()
        self.mode = mode
        self.gamma = spec.gamma
        self.config = config
        self.theta = np.zeros(spec.feature_dim)
        self.w = np.zeros(spec.feature_dim)
        self.scale: float | None = None
        self.least_squares = mode == "evaluation" and spec.feature_dim <= config.max_ls_dim
        if self.least_squares:
            self.A = np.zeros((spec.feature_dim, spec.feature_dim))
            self.b = np.zeros(spec.feature_dim)
            self.steps = 0
            self.batches = 0

    def q_values(self, feature_index: np.ndarray, feature_value: np.ndarray) -> np.ndarray:
        return np.einsum("...k,...k->...", self.theta[feature_index], feature_value)

    def update(self, episodes: Sequence[Episode]) -> None:
        if self.scale is None:
            norms = [float(np.max(np.sum(ep.feature_value ** 2, axis=-1))) for ep in episodes]
            self.scale = max(max(norms, default=1.0), 1e-8)
        if self.least_squares:
            self._least_squares(episodes)
            return
        for ep in episodes:
            self._episode(ep)

    def _least_squares(self, episodes: Sequence[Episode]) -> None:
        self.batches += 1
        for ep in episodes:
            local = localize(ep.feature_index, ep.feature_value)
            if local.support.size == 0 or ep.actions.size == 0:
                continue
            A, b = episode_statistics(local, ep.actions, ep.rewards, ep.discounts, ep.target_probs, self.config.lam)
            self.A[np.ix_(local.support, local.support)] += A
            self.b[local.support] += b
            self.steps += ep.actions.size
        if self.steps:
            seen = np.flatnonzero(np.any(self.A != 0, axis=0) | np.any(self.A != 0, axis=1))
            A, b = self.A[np.ix_(seen, seen)] / self.steps, self.b[seen] / self.steps
            self.theta = np.zeros_like(self.theta)
            eta = self.config.eta / self.batches if self.config.eta_schedule == "vanishing" else self.config.eta
            self.theta[seen] = solve(A, b, eta, self.config.refinements)

    def _episode(self, ep: Episode) -> None:
        cfg = self.config
        # ||e|| <= ||phi|| / (1 - gamma lam), so (1 - gamma lam) / ||phi||^2 keeps alpha ||e|| ||phi|| bounded.
        shrink = (1.0 - self.gamma * cfg.lam) / self.scale
        alpha, beta = cfg.alpha * shrink, cfg.beta * shrink
        local = localize(ep.feature_index, ep.feature_value)
        if local.support.size == 0:
            return
        theta, w = self.theta[local.support].copy(), self.w[local.support].copy()
        e = np.zeros_like(theta)
        rows = np.arange(ep.actions.size)
        for t in rows:
            a = int(ep.actions[t])
            pi_t = self._policy(ep, local, theta, t)
            if t > 0:
                e *= trace_decay(float(ep.discounts[t - 1]), cfg.lam, float(pi_t[a]))
            phi_ix, phi_v = local.index[t, a], local.value[t, a]
            np.add.at(e, phi_ix, phi_v)
            pi_next = self._policy(ep, local, theta, t + 1)
            bar_ix, bar_v = expected_next(local.index[t + 1], local.value[t + 1], pi_next)
            tdc_step(theta, w, e, phi_ix, phi_v, bar_ix, bar_v, float(ep.rewards[t]),
                     float(ep.discounts[t]), alpha, beta, cfg.reg)
        self.theta[local.support] = theta
        self.w[local.support] = w

    def _policy(self, ep: Episode, local, theta: np.ndarray, t: int) -> np.ndarray:
        if self.mode == "evaluation":
            return ep.target_probs[t]
        return greedy(np.sum(theta[local.index[t]] * local.value[t], axis=-1))


def make_learner(spec: EnvSpec, mode: str) -> GTBLearner:
    """Create a fresh learner for one environment instance."""
    return GTBLearner(spec, mode)


def variant(**overrides: object):
    """A factory for a learner with some ``Config`` fields changed, for ablations."""
    config = Config(**overrides)  # type: ignore[arg-type]
    return lambda spec, mode: GTBLearner(spec, mode, config)
