"""The RTB-LS mathematics: traces, per-episode statistics, and the regularized solve."""
import numpy as np


def episode_statistics(phi, phi_bar_next, pi_taken, rewards, discounts, lam):
    """Return the per-episode sums A_k, b_k, C_k with tree-backup traces.

    e_0 = phi_0 and e_t = gamma_{t-1} * lam * pi(a_t|x_t) * e_{t-1} + phi_t.
    """
    d = phi.shape[1]
    A, b, C = np.zeros((d, d)), np.zeros(d), np.zeros((d, d))
    e = np.zeros(d)
    for t in range(len(rewards)):
        e = (discounts[t - 1] * lam * pi_taken[t] * e if t > 0 else 0.0) + phi[t]
        A += np.outer(e, discounts[t] * phi_bar_next[t] - phi[t])
        b += rewards[t] * e
        C += np.outer(phi[t], phi[t])
    return A, b, C


def solve(A, b, C, eta):
    """theta = -(A^T C^+ A + eta I)^{-1} A^T C^+ b."""
    Cp = np.linalg.pinv(C)
    M = A.T @ Cp @ A
    return -np.linalg.solve(M + eta * np.eye(len(b)), A.T @ Cp @ b)
