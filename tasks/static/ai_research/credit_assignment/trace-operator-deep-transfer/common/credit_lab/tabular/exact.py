"""Exact dynamic-programming solutions for :class:`TabularMDP`.

Everything here runs in NumPy and SciPy on the host. Policies are ``(S, A)``
arrays of action probabilities.
"""

from __future__ import annotations

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla

from credit_lab.tabular.mdp import TabularMDP


def _policy_system(mdp: TabularMDP, gamma: float, policy: np.ndarray) -> tuple[sp.csr_matrix, np.ndarray]:
    """Discounted continuation matrix γ P_π (terminal transitions removed) and expected rewards r_π."""
    S, A, K = mdp.next_states.shape
    weight = policy[:, :, None] * mdp.next_probs
    r_pi = np.sum(weight * mdp.rewards, axis=(1, 2))
    cont = weight * (~mdp.terminal) * gamma
    rows = np.repeat(np.arange(S), A * K)
    matrix = sp.csr_matrix((cont.reshape(-1), (rows, mdp.next_states.reshape(-1))), shape=(S, S))
    return matrix, r_pi


def state_values(mdp: TabularMDP, gamma: float, policy: np.ndarray) -> np.ndarray:
    """V^π for every state, by a sparse linear solve of (I − γ P_π) V = r_π.

    Args:
        mdp: The MDP.
        gamma: Discount in [0, 1); with γ = 1 every policy must terminate.
        policy: ``(S, A)`` action probabilities.

    Returns:
        ``(S,)`` float64 state values.
    """
    matrix, r_pi = _policy_system(mdp, gamma, policy)
    system = sp.identity(mdp.num_states, format="csc") - matrix.tocsc()
    return np.asarray(spla.spsolve(system, r_pi), dtype=np.float64)


def q_from_v(mdp: TabularMDP, gamma: float, v: np.ndarray) -> np.ndarray:
    """One-step lookahead Q(s, a) = Σ p (r + γ (1 − terminal) V(s')), shape ``(S, A)``."""
    cont = np.where(mdp.terminal, 0.0, gamma * v[mdp.next_states])
    return np.sum(mdp.next_probs * (mdp.rewards + cont), axis=-1)


def q_values(mdp: TabularMDP, gamma: float, policy: np.ndarray) -> np.ndarray:
    """Exact Q^π, shape ``(S, A)``."""
    return q_from_v(mdp, gamma, state_values(mdp, gamma, policy))


def greedy(q: np.ndarray) -> np.ndarray:
    """Greedy policy with ties split evenly, shape ``(S, A)``."""
    best = np.isclose(q, q.max(axis=1, keepdims=True), rtol=0.0, atol=1e-12)
    return best / best.sum(axis=1, keepdims=True)


def optimal_q(mdp: TabularMDP, gamma: float, max_iterations: int = 200) -> np.ndarray:
    """Q* by policy iteration, shape ``(S, A)``.

    Raises:
        RuntimeError: Policy iteration did not stabilize within ``max_iterations``.
    """
    policy = np.full((mdp.num_states, mdp.num_actions), 1.0 / mdp.num_actions)
    for _ in range(max_iterations):
        q = q_values(mdp, gamma, policy)
        improved = greedy(q)
        if np.array_equal(improved > 0, policy > 0):
            return q
        policy = improved
    raise RuntimeError("policy iteration did not converge")


def start_value(mdp: TabularMDP, gamma: float, policy: np.ndarray) -> float:
    """Expected discounted return from the start distribution under ``policy``."""
    return float(mdp.initial @ state_values(mdp, gamma, policy))


def normalized_return(mdp: TabularMDP, gamma: float, policy: np.ndarray) -> float:
    """Start value of ``policy`` scaled so the uniform policy is 0 and the optimum is 1.

    Returns NaN when the optimal and uniform values coincide.
    """
    uniform = np.full((mdp.num_states, mdp.num_actions), 1.0 / mdp.num_actions)
    low = start_value(mdp, gamma, uniform)
    high = start_value(mdp, gamma, greedy(optimal_q(mdp, gamma)))
    if np.isclose(high, low):
        return float("nan")
    return (start_value(mdp, gamma, policy) - low) / (high - low)
