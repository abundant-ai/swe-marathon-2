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
import scipy.sparse as sp
from scipy.linalg import LinAlgError, cho_factor, cho_solve

from .episode import LocalEpisode


def episode_statistics(local: LocalEpisode, actions: np.ndarray, rewards: np.ndarray, discounts: np.ndarray,
                       target: np.ndarray, lam: float) -> tuple[np.ndarray, np.ndarray]:
    """Local ``(A, b)`` of one episode in evaluation mode, shapes ``(m, m)`` and ``(m,)``.

    Builds every u_s as a dense row of U (T x m) in one scatter, runs the backward recursion
    z_s = u_s + c_{s+1} z_{s+1} over rows, and forms A = sum_s phi_s z_s^T as one sparse-dense
    product. The cost is O(T m) memory and O(T k m) time.
    """
    m, T = local.support.size, actions.size
    steps = np.arange(T)
    # c_{s+1} = gamma_s lam pi(a_{s+1} | x_{s+1}) multiplies the tail z_{s+1}; there is no tail after T-1.
    carry = np.zeros(T)
    carry[:-1] = discounts[:-1] * lam * target[steps[1:], actions[1:]]
    # u_s = gamma_s phi_bar_{s+1} - phi_s, with phi_bar_{s+1} = sum_a pi(a | x_{s+1}) phi(x_{s+1}, a).
    U = np.zeros((T, m))
    bar = local.value[1:T + 1] * target[1:T + 1, :, None] * discounts[:, None, None]
    np.add.at(U, (np.broadcast_to(steps[:, None, None], bar.shape), local.index[1:T + 1]), bar)
    phi_ix, phi_v = local.index[steps, actions], local.value[steps, actions]  # (T, k)
    np.add.at(U, (np.broadcast_to(steps[:, None], phi_ix.shape), phi_ix), -phi_v)
    Z, y = U, np.empty(T)  # Z overwrites U in place, from the end
    tail = 0.0
    for s in range(T - 1, -1, -1):
        if s + 1 < T:
            Z[s] += carry[s] * Z[s + 1]
        tail = rewards[s] + carry[s] * tail
        y[s] = tail
    rows = np.broadcast_to(steps[:, None], phi_ix.shape).ravel()
    Phi = sp.csr_matrix((phi_v.ravel(), (phi_ix.ravel(), rows)), shape=(m, T))  # columns phi_s
    return Phi @ Z, Phi @ y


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
