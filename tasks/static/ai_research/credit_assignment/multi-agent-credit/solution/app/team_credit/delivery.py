"""Infer how rewards are delivered and recover per-step rewards by least squares.

In every delivery mode a reward earned at step t is delivered at a step
f(t) ≥ t, scaled by γ^(t − f(t)), and f(t) ≤ T − 1. So each delivered value
is a known linear combination of per-step rewards once f is known:

    d_{t'} = Σ_{t: f(t) = t'} γ^(t − t') r(x_t, a_t).

The mode is read off where non-zero rewards appear before the last step of
an episode: nowhere (everything at the end), only at steps t' with
(t' + 1) divisible by some K ≥ 2 (blocks of K), or from some first step D on
(a delay of D, or no delay when D = 0). Between a delay of D and no delay,
the hypothesis with the smaller least-squares residual wins.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import gcd

import numpy as np
import scipy.sparse as sp
from scipy.sparse.linalg import lsqr


@dataclass(frozen=True)
class Hypothesis:
    """A delivery rule: ``mode`` in {immediate, delayed, windowed, episodic} with its parameter."""

    mode: str
    delay: int = 0
    window: int = 1


def delivery_step(t: np.ndarray, length: int, rule: Hypothesis) -> np.ndarray:
    """f(t) for steps ``t`` of an episode with ``length`` transitions."""
    last = length - 1
    if rule.mode == "immediate":
        return t
    if rule.mode == "delayed":
        return np.minimum(t + rule.delay, last)
    if rule.mode == "windowed":
        return np.minimum((t // rule.window + 1) * rule.window - 1, last)
    return np.full_like(t, last)


def candidate_rules(early_steps: np.ndarray, any_reward: bool) -> list[Hypothesis]:
    """Delivery rules consistent with the steps where rewards arrived before an episode's end.

    Args:
        early_steps: Distinct steps t' < T − 1 with a non-zero delivered reward.
        any_reward: Whether any non-zero reward was delivered at all.

    Returns:
        One or two rules, most specific first.
    """
    if len(early_steps) == 0:
        return [Hypothesis("episodic")] if any_reward else [Hypothesis("immediate")]
    g = 0
    for t in early_steps.tolist():
        g = gcd(g, int(t) + 1)
    if g >= 2:
        return [Hypothesis("windowed", window=g)]
    first = int(early_steps.min())
    if first == 0:
        return [Hypothesis("immediate")]
    return [Hypothesis("delayed", delay=first), Hypothesis("immediate")]


def aggregation(lengths: np.ndarray, gamma: float, rule: Hypothesis) -> tuple[sp.csr_matrix, np.ndarray]:
    """The linear map from per-step rewards to delivered rewards under a rule.

    Args:
        lengths: ``(E,)`` episode lengths, in data order.
        gamma: Discount factor.
        rule: Delivery rule.

    Returns:
        ``(G, rows)``: ``G[k, t] = γ^(t − f(t))`` when step t is delivered in equation k, and
        ``rows[k]`` is the global step whose delivered value is equation k's right-hand side.
    """
    n = int(np.sum(lengths))
    offsets = np.concatenate([[0], np.cumsum(lengths)])
    t = np.concatenate([np.arange(L) for L in lengths]) if len(lengths) else np.zeros(0, dtype=np.int64)
    when = np.concatenate([delivery_step(np.arange(L), L, rule) for L in lengths]) if len(lengths) else t
    episode = np.repeat(np.arange(len(lengths)), lengths)
    target_row = offsets[episode] + when
    weights = gamma ** (t - when).astype(np.float64)
    unique_rows, eq = np.unique(target_row, return_inverse=True)
    return sp.csr_matrix((weights, (eq, np.arange(n))), shape=(len(unique_rows), n)), unique_rows


def fit_rewards(lengths: np.ndarray, basis: sp.csr_matrix, delivered: np.ndarray, gamma: float, rule: Hypothesis,
                iterations: int, damp: float) -> tuple[np.ndarray, float]:
    """Least-squares coefficients of per-step rewards written in a basis, under a delivery rule.

    Per-step rewards are ``basis @ w``. LSQR started at zero returns the minimum-norm solution, so
    when the data do not determine every reward, the basis's scaling decides which explanation wins.

    Args:
        lengths: Episode lengths.
        basis: ``(n, m)`` sparse basis, one row per step.
        delivered: ``(n,)`` delivered rewards, episodes concatenated.
        gamma: Discount factor.
        rule: Delivery rule.
        iterations: LSQR iteration cap.
        damp: Ridge damping.

    Returns:
        ``(w (m,), mean squared residual)``.
    """
    G, rows = aggregation(lengths, gamma, rule)
    M = (G @ basis).tocsr()
    rhs = delivered[rows]
    solution = lsqr(M, rhs, damp=damp, iter_lim=iterations)[0]
    residual = rhs - M @ solution
    return solution, float(np.mean(residual ** 2)) if len(residual) else 0.0
