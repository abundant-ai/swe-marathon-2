"""Least-squares tree-backup: the statistics A and b of one episode, and the regularized solve.

Math. With u_t = gamma_t phi_bar_{t+1} - phi_t and c_t = gamma_{t-1} lam pi(a_t | x_t), the
backward-view sums A = sum_t e_t u_t^T and b = sum_t e_t r_t, where e_t = c_t e_{t-1} + phi_t,
equal the forward-view sums A = sum_s phi_s z_s^T and b = sum_s phi_s y_s with
z_s = u_s + c_{s+1} z_{s+1} and y_s = r_s + c_{s+1} y_{s+1}. The forward view costs O(k m) per
step for k active features and m episode features, because phi_s is sparse.

Solve. theta solves A_n theta = -b_n for the per-step averages A_n, b_n by iterated Tikhonov
regularization (see ``solve``) with a regularization weight that vanishes as batches accumulate, so
the limit is the tree-backup projected fixed point A theta = -b exactly whenever A is nonsingular.
"""

from __future__ import annotations

import numpy as np
from scipy.linalg import LinAlgError, cho_factor, cho_solve

from .episode import LocalEpisode, expected_next


def episode_statistics(local: LocalEpisode, actions: np.ndarray, rewards: np.ndarray, discounts: np.ndarray,
                       target: np.ndarray, lam: float) -> tuple[np.ndarray, np.ndarray]:
    """Local ``(A, b)`` of one episode in evaluation mode, shapes ``(m, m)`` and ``(m,)``."""
    m, T = local.support.size, actions.size
    A, b = np.zeros((m, m)), np.zeros(m)
    z, y = np.zeros(m), 0.0
    for s in range(T - 1, -1, -1):
        if s + 1 < T:
            c_next = discounts[s] * lam * target[s + 1, actions[s + 1]]
            z *= c_next
            y *= c_next
        else:
            z[:] = 0.0
        a = actions[s]
        phi_ix, phi_v = local.index[s, a], local.value[s, a]
        bar_ix, bar_v = expected_next(local.index[s + 1], local.value[s + 1], target[s + 1])
        np.add.at(z, bar_ix, discounts[s] * bar_v)
        np.add.at(z, phi_ix, -phi_v)
        y += rewards[s]
        np.add.at(A, phi_ix, phi_v[:, None] * z[None, :])
        np.add.at(b, phi_ix, phi_v * y)
    return A, b


def solve(A: np.ndarray, b: np.ndarray, eta: float, refinements: int) -> np.ndarray:
    """Approximate minimum-norm least-squares solution of A theta = -b by iterated Tikhonov.

    With G = A^T A + eta s I (s the mean diagonal of A^T A), each refinement
    theta <- theta + G^{-1}(-A^T b - A^T A theta) shrinks the error along a singular direction with
    value sigma^2 by eta s / (sigma^2 + eta s). Well-determined directions become exact after a few
    refinements and poorly determined ones stay near zero, without the bias of a single ridge solve
    and at the cost of one Cholesky factorization. If the factorization fails because eta is below
    what the numerically singular gram matrix allows, the minimum-norm least-squares solution is
    returned instead.
    """
    gram = A.T @ A
    rhs = -A.T @ b
    s = float(np.mean(np.diag(gram))) or 1.0
    try:
        factor = cho_factor(gram + eta * s * np.eye(gram.shape[0]), lower=True, check_finite=False)
    except LinAlgError:  # eta too small for a numerically singular gram: take the minimum-norm solution
        return np.linalg.lstsq(A, -b, rcond=None)[0]
    theta = np.zeros_like(rhs)
    for _ in range(refinements):
        theta += cho_solve(factor, rhs - gram @ theta, check_finite=False)
    return theta
