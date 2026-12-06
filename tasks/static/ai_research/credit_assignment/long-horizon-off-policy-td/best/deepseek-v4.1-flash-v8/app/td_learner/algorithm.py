"""The mathematics of the learner, kept apart from the vectorised bookkeeping.

Algorithm: **Bounded-trace Accumulated Least-Squares TD(lambda)** (BAL-TD).

For a behaviour episode ``x_0, a_0, r_0, x_1, ...`` the learner maintains, in
exact arithmetic,

    e_t = gamma_{t-1} c_t e_{t-1} + phi(x_t, a_t)                      (trace)
    A   += e_t (phi(x_t, a_t) - gamma_t phi_bar(x_{t+1}))^T             (matrix)
    b   += e_t r_t                                                      (vector)
    theta = (A + ridge * N * I)^{-1} b                                  (solve)

with the per-decision coefficient ``c_t = lambda * min(1, rho_t)`` (Retrace) or
``c_t = lambda * rho_t``, ``rho_t = pi(a_t | x_t) / mu(a_t | x_t)``, and the
bootstrap expectation ``phi_bar(x) = sum_a pi(a | x) phi(x, a)``.  The targets
``pi`` and the ratios ``rho`` are computed from *frozen* target weights that are
refreshed every ``sync`` batches, which makes the accumulated operator a
contraction and keeps the trace's importance weights from chasing the estimate.

This is off-policy LSTD(lambda) with three differences that matter in practice:

* the trace is **pruned** and **capped** so each step touches at most
  ``max_trace_slots`` features -- O(d) time and memory instead of a growing
  trace;
* the solve is **incremental** and re-run after every batch, so the estimate is
  always the least-squares solution of the accumulated normal equations (this
  is where stability comes from: it is a *solve*, not a semi-gradient step);
* the normal equations are accumulated **sparsely** for large ``d`` and
  **densely** (BLAS) for small ``d``.

The functions in this module are pure and unit-testable; :mod:`learner` provides
the vectorised driver.
"""

from __future__ import annotations

import numpy as np

from credit_lab.types import sparse_dot


def retrace_coeff(lam: float, rho: float, retrace: bool = True) -> float:
    """Per-decision trace coefficient from lambda and an importance ratio."""
    if retrace:
        return lam * min(1.0, float(rho))
    return lam * float(rho)


def trace_decay(discount: float, coeff: float) -> float:
    """Factor by which the eligibility trace decays across one transition."""
    return float(discount) * float(coeff)


def normal_equations_terms(
    trace_index: np.ndarray,
    trace_value: np.ndarray,
    phi_index: np.ndarray,
    phi_value: np.ndarray,
    next_index: np.ndarray,
    next_value: np.ndarray,
    discount: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Sparse outer terms of one step's update to ``A``.

    Returns the concatenated row/column indices and values of
    ``e (phi - gamma * phi_bar)^T`` in COO form.

    Args:
        trace_index: Active indices of ``e``.
        trace_value: Matching values of ``e``.
        phi_index: Active indices of ``phi(x_t, a_t)``.
        phi_value: Matching values.
        next_index: Active indices of ``phi_bar(x_{t+1})``.
        next_value: Matching values.
        discount: ``gamma_t``.

    Returns:
        ``(rows, cols, vals)`` ready to feed to a COO matrix.
    """
    n1 = trace_index.shape[0]
    n2 = phi_index.shape[0]
    n3 = next_index.shape[0]
    rows = np.concatenate([np.repeat(trace_index, n2), np.repeat(trace_index, n3)])
    cols = np.concatenate([np.tile(phi_index, n1), np.tile(next_index, n1)])
    vals = np.concatenate([
        np.repeat(trace_value, n2) * np.tile(phi_value, n1),
        -float(discount) * np.repeat(trace_value, n3) * np.tile(next_value, n1),
    ])
    return rows, cols, vals


def residual_gradient(features_index: np.ndarray, features_value: np.ndarray,
                      theta: np.ndarray) -> np.ndarray:
    """Gradient of the ridge least-squares objective at ``theta`` (matrix-free)."""
    residual = sparse_dot(features_index, features_value, theta)
    grad = np.zeros(theta.shape[0])
    np.add.at(grad, features_index.reshape(-1),
              (residual[:, None] * features_value).reshape(-1))
    return grad
