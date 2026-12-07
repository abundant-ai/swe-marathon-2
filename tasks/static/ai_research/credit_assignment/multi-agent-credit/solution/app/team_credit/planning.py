"""Policy evaluation on the empirical model, completed by an additive fallback.

The completed action value at a state x is

    Q̃(x, b) = f(x, b) + Σ_{p at x} Δ_p 1[b = b_p],   f(x, b) = c(x) + Σ_i g_i(x, b_i),

with Δ_p = Q_p − f(x, b_p) at the visited pairs and Q_p = r_p + G_p V. The
additive part f is a count-weighted ridge fit to Q at the visited pairs of
each state; it only matters for joint actions never seen at x. The value is
the expectation of Q̃ under the full product policy:

    V(x) = F(x) + Σ_{p at x} π_p (Q_p − f_p),   F(x) = c(x) + Σ_i ⟨g_i(x, ·), π_i(· | x)⟩.

With f fixed this is linear in V: (I − W G) V = F − W f + W r, where
W[x, p] = π_p. ``evaluate`` alternates the solve and the fit of f a few times.
When every joint action of x has been visited, Σ_p π_p = 1 and V(x) is the
model's Bellman value, whatever f is.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import scipy.sparse as sp
from scipy.sparse.linalg import lsqr, spsolve

from team_credit.model import Model, pair_probs

ROUNDS = 3
FALLBACK_DAMP = 1e-3
FALLBACK_ITERATIONS = 300
FALLBACK_SCALE = 1.0  # 0 keeps only the per-state mean (an ablation)


@dataclass(frozen=True)
class Evaluation:
    """The completed model's values.

    Attributes:
        values: ``(X,)`` V.
        q: ``(P,)`` Q at the visited pairs.
        constant: ``(X,)`` c.
        additive: ``(X, N, A)`` g.
        delta: ``(P,)`` Δ.
    """

    values: np.ndarray
    q: np.ndarray
    constant: np.ndarray
    additive: np.ndarray
    delta: np.ndarray


def fit_additive(model: Model, q: np.ndarray, num_actions: int) -> tuple[np.ndarray, np.ndarray]:
    """Count-weighted ridge fit of c(x) + Σ_i g_i(x, b_i) to Q at the visited pairs.

    Returns:
        ``(c (X,), g (X, N, A))``.
    """
    X = model.num_states
    P, N = model.pair_actions.shape
    if P == 0:
        return np.zeros(X), np.zeros((X, N, num_actions))
    w = np.sqrt(model.counts)
    x = model.pair_state
    cols = [x] + [X + (x * N + i) * num_actions + model.pair_actions[:, i] for i in range(N)]
    rows = np.tile(np.arange(P), N + 1)
    M = sp.csr_matrix((np.tile(w, N + 1), (rows, np.concatenate(cols))), shape=(P, X * (1 + N * num_actions)))
    # Centre on the per-state mean so the ridge shrinks toward it, not toward zero.
    mean = np.bincount(x, weights=model.counts * q, minlength=X) / np.maximum(
        np.bincount(x, weights=model.counts, minlength=X), 1e-300)
    sol = lsqr(M, w * (q - mean[x]), damp=FALLBACK_DAMP, iter_lim=FALLBACK_ITERATIONS)[0]
    return mean + FALLBACK_SCALE * sol[:X], FALLBACK_SCALE * sol[X:].reshape(X, N, num_actions)


def additive_at_pairs(model: Model, constant: np.ndarray, additive: np.ndarray) -> np.ndarray:
    """f(x_p, b_p) for every pair."""
    out = constant[model.pair_state].copy()
    for i in range(model.pair_actions.shape[1]):
        out += additive[model.pair_state, i, model.pair_actions[:, i]]
    return out


def solve_values(model: Model, weights: np.ndarray, offset: np.ndarray) -> np.ndarray:
    """Solve (I − W G) V = offset + W r, with W[x, p] = ``weights[p]``."""
    X = model.num_states
    W = sp.csr_matrix((weights, (model.pair_state, np.arange(len(weights)))), shape=(X, len(weights)))
    system = (sp.identity(X, format="csr") - W @ model.next_weights).tocsc()
    rhs = offset + W @ model.rewards
    return np.atleast_1d(spsolve(system, rhs))


def evaluate(model: Model, probs: np.ndarray, num_actions: int) -> Evaluation:
    """Evaluate the product policy ``probs (X, N, A)`` on the completed model."""
    X = model.num_states
    N = probs.shape[1]
    raw = pair_probs(model, probs)
    covered = np.bincount(model.pair_state, weights=raw, minlength=X)
    # Round 0: the policy restricted to visited joint actions.
    norm = raw / np.maximum(covered[model.pair_state], 1e-300)
    values = solve_values(model, norm, np.zeros(X))
    q = model.rewards + model.next_weights @ values
    for _ in range(ROUNDS):
        constant, additive = fit_additive(model, q, num_actions)
        f = additive_at_pairs(model, constant, additive)
        F = constant + (additive * probs).sum(axis=(1, 2))
        offset = F - np.bincount(model.pair_state, weights=raw * f, minlength=X)
        values = solve_values(model, raw, offset)
        q = model.rewards + model.next_weights @ values
    # Δ against the same f used in the last solve, so E_π Q̃(x, ·) = V(x) exactly.
    delta = q - f
    return Evaluation(values=values, q=q, constant=constant, additive=additive.reshape(X, N, num_actions),
                      delta=delta)
