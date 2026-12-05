"""The update rule, written for one transition on plain vectors.

Notation (all vectors live in one coordinate system):
    phi        features of (x_t, a_t)
    phi_bar    sum_a pi(a | x_{t+1}) phi(x_{t+1}, a), zero at a terminal state
    e          eligibility trace, e_t = gamma_{t-1} lam pi(a_t | x_t) e_{t-1} + phi_t
    delta      r_t + gamma_t theta . phi_bar - theta . phi

Expected update of tree-backup(lam): b + A theta with A = E[e_t (gamma_t phi_bar - phi_t)^T],
b = E[e_t r_t]. With C = E[phi phi^T], TDC follows the gradient of the projected Bellman error
(b + A theta)^T C^{-1} (b + A theta) with w tracking C^{-1}(b + A theta):

    theta <- theta + alpha (delta e - (gamma phi_bar - phi)(e . w) - phi (phi . w))
    w     <- w + beta (delta e - phi (phi . w) - reg w)

``reg`` > 0 is the regularized correction of TDRC (Ghiassian et al., 2020): w then tracks
(C + reg I)^{-1}(b + A theta), which shrinks the correction and moves the method toward TD
while keeping the same fixed point A theta = -b.
"""

from __future__ import annotations

import numpy as np


def trace_decay(gamma_prev: float, lam: float, pi_taken: float) -> float:
    """Tree-backup trace coefficient gamma_{t-1} lam pi(a_t | x_t), in [0, lam]."""
    return gamma_prev * lam * pi_taken


def tdc_step(theta: np.ndarray, w: np.ndarray, e: np.ndarray, phi_ix: np.ndarray, phi_v: np.ndarray,
             bar_ix: np.ndarray, bar_v: np.ndarray, reward: float, gamma: float,
             alpha: float, beta: float, reg: float) -> None:
    """Apply one TDC transition in place. ``phi`` and ``phi_bar`` are sparse (index, value) pairs."""
    q_taken = float(theta[phi_ix] @ phi_v)
    q_next = float(theta[bar_ix] @ bar_v) if bar_ix.size else 0.0
    delta = reward + gamma * q_next - q_taken
    e_w = float(e @ w)
    phi_w = float(w[phi_ix] @ phi_v)
    theta += alpha * delta * e
    np.add.at(theta, phi_ix, alpha * (e_w - phi_w) * phi_v)
    if bar_ix.size:
        np.add.at(theta, bar_ix, -alpha * gamma * e_w * bar_v)
    w *= 1.0 - beta * reg
    w += beta * delta * e
    np.add.at(w, phi_ix, -beta * phi_w * phi_v)
