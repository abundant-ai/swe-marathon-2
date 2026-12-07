"""Exact solutions for finite instances: values, occupancy, best fit, errors.

All functions are pure. They are the ground truth for experiments: the error
of any learner is measured against them.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla

from .mdp import FeatureMap, FiniteMDP, Instance


def state_values(mdp: FiniteMDP, policy: np.ndarray, gamma: float) -> np.ndarray:
    """Solve V^pi = r_pi + gamma P_pi V^pi exactly for an infinite horizon.

    Truncated episodes bootstrap, so the infinite-horizon values are the
    correct targets for every instance.

    Args:
        mdp: The MDP.
        policy: ``(S, A)`` policy.
        gamma: Discount factor in (0, 1).

    Returns:
        ``(S,)`` state values, zero on terminal states.
    """
    S = mdp.num_states
    r_pi = np.where(mdp.terminal, 0.0, (policy * mdp.reward_mean).sum(1))
    system = sp.identity(S, format="csc") - gamma * mdp.transition_matrix(policy).tocsc()
    values = spla.spsolve(system, r_pi)
    values[mdp.terminal] = 0.0
    return np.asarray(values, dtype=np.float64)


def action_values(mdp: FiniteMDP, state_value: np.ndarray, gamma: float) -> np.ndarray:
    """Turn state values into action values: Q(s, a) = R(s, a) + gamma E[V(s')].

    Returns:
        ``(S, A)`` action values, zero on terminal states.
    """
    S, A = mdp.num_states, mdp.num_actions
    q = mdp.reward_mean.reshape(-1) + gamma * (mdp.action_transition_matrix() @ state_value)
    q = q.reshape(S, A)
    q[mdp.terminal] = 0.0
    return q


def q_pi(mdp: FiniteMDP, policy: np.ndarray, gamma: float) -> np.ndarray:
    """Exact Q^pi of a policy. Returns ``(S, A)``."""
    return action_values(mdp, state_values(mdp, policy, gamma), gamma)


def greedy(q: np.ndarray) -> np.ndarray:
    """Greedy policy for action values, splitting ties uniformly.

    Args:
        q: ``(..., A)`` action values.

    Returns:
        ``(..., A)`` probabilities.
    """
    best = q >= q.max(axis=-1, keepdims=True) - 1e-12
    return best / best.sum(axis=-1, keepdims=True)


def q_star(mdp: FiniteMDP, gamma: float, max_iterations: int = 20_000) -> np.ndarray:
    """Exact Q* by policy iteration.

    An action changes only when another improves on it by more than a
    relative 1e-10, so exact ties do not make the iteration cycle.

    Args:
        mdp: The MDP.
        gamma: Discount factor.
        max_iterations: Cap on improvement steps. An improvement can travel back
            only one state per step through states whose current action waits,
            so a corridor of length L can take about L steps.

    Returns:
        ``(S, A)`` optimal action values.

    Raises:
        RuntimeError: Policy iteration did not converge within the cap.
    """
    S, A = mdp.num_states, mdp.num_actions
    chosen = np.zeros(S, dtype=np.int64)
    for _ in range(max_iterations):
        q = q_pi(mdp, np.eye(A)[chosen], gamma)
        best = q.argmax(1)
        tolerance = 1e-10 * max(1.0, float(np.abs(q).max()))
        improves = q[np.arange(S), best] > q[np.arange(S), chosen] + tolerance
        if not improves.any():
            return q
        chosen = np.where(improves, best, chosen)
    raise RuntimeError("policy iteration did not converge")


def policy_return(mdp: FiniteMDP, policy: np.ndarray, gamma: float) -> float:
    """Expected discounted return of a policy from the start distribution."""
    return float(mdp.start @ state_values(mdp, policy, gamma))


def occupancy(mdp: FiniteMDP, behavior: np.ndarray, horizon: int) -> np.ndarray:
    """Normalized state-action visit distribution d_mu of the data generator.

    Counts expected visits to each non-terminal (s, a) over episodes that start
    from ``mdp.start``, follow ``behavior``, and stop at a terminal state or
    after ``horizon`` transitions. This is the distribution of transitions the
    learner sees.

    Args:
        mdp: The MDP.
        behavior: ``(S, A)`` behavior policy.
        horizon: Episode length cap.

    Returns:
        ``(S, A)`` nonnegative weights summing to 1.
    """
    P = mdp.transition_matrix(behavior).T.tocsr()
    state_dist = mdp.start.copy()
    visits = np.zeros(mdp.num_states)
    for _ in range(horizon):
        visits += state_dist
        state_dist = P @ state_dist
        if state_dist.sum() < 1e-12:
            break
    weights = visits[:, None] * behavior
    weights[mdp.terminal] = 0.0
    return weights / weights.sum()


def best_fit(features: FeatureMap, weights: np.ndarray, target: np.ndarray) -> np.ndarray:
    """Weighted least squares: argmin_theta || Phi theta - target ||_weights.

    Solves the normal equations (Phi^T D Phi + r I) theta = Phi^T D target with
    a sparse direct solver. The tiny ridge r (1e-10 of the mean diagonal) only
    picks a solution in directions the weights do not constrain; it changes the
    fitted values on the support of the weights negligibly.

    Args:
        features: Feature map.
        weights: ``(S, A)`` nonnegative weights, such as ``occupancy``.
        target: ``(S, A)`` values to fit, such as Q^pi.

    Returns:
        ``(d,)`` weights theta-bar.
    """
    phi = features.dense()
    D = sp.diags(weights.reshape(-1))
    gram = (phi.T @ D @ phi).tocsc()
    ridge = 1e-10 * max(float(gram.diagonal().mean()), 1e-300)
    rhs = np.asarray(phi.T @ (weights.reshape(-1) * target.reshape(-1))).reshape(-1)
    return np.asarray(spla.spsolve(gram + ridge * sp.identity(features.dim, format="csc"), rhs))


def semi_gradient_system(instance: Instance, policy: np.ndarray,
                         behavior: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Expected off-policy linear TD(0) system M theta = b.

    M = Phi^T D (Phi - gamma P Pi Phi) and b = Phi^T D R, with D the behavior
    occupancy and Pi the target policy's bootstrap expectation. Expected
    semi-gradient TD(0) moves theta along b - M theta, so it diverges for small
    step sizes when M has an eigenvalue with negative real part, and its fixed
    point is M^{-1} b when M is invertible.

    Args:
        instance: The instance; d must be small enough for a dense ``(d, d)``.
        policy: ``(S, A)`` target policy for the bootstrap expectation.
        behavior: ``(S, A)`` behavior policy defining D.

    Returns:
        ``(M, b)`` as dense arrays of shapes ``(d, d)`` and ``(d,)``.
    """
    mdp, gamma = instance.mdp, instance.gamma
    S, A = mdp.num_states, mdp.num_actions
    phi = instance.features.dense()
    D = sp.diags(occupancy(mdp, behavior, instance.horizon).reshape(-1))
    expect = sp.csr_matrix((policy.reshape(-1), (np.repeat(np.arange(S), A), np.arange(S * A))),
                           shape=(S, S * A))
    next_phi = mdp.action_transition_matrix() @ (expect @ phi)
    M = (phi.T @ D @ (phi - gamma * next_phi)).toarray()
    b = np.asarray(phi.T @ D @ mdp.reward_mean.reshape(-1)).reshape(-1)
    return M, b


def td_fixed_point(instance: Instance, policy: np.ndarray, behavior: np.ndarray) -> np.ndarray | None:
    """Off-policy linear TD(0) fixed point M^{-1} b, or ``None`` if M is singular.

    Used to construct and check counterexamples. See ``semi_gradient_system``.
    """
    M, b = semi_gradient_system(instance, policy, behavior)
    try:
        return np.linalg.solve(M, b)
    except np.linalg.LinAlgError:
        return None


def weighted_norm(values: np.ndarray, weights: np.ndarray) -> float:
    """|| values ||_weights = sqrt(sum weights * values^2)."""
    return float(np.sqrt(np.sum(weights * values**2)))


@dataclass(frozen=True)
class EvaluationTruth:
    """Ground truth needed to measure a learner's error in evaluation mode.

    Attributes:
        q: ``(S, A)`` exact Q^pi.
        weights: ``(S, A)`` behavior occupancy d_mu.
        best_error: || Phi theta-bar - Q^pi ||_mu.
        scale: Normalizer max(|| Q^pi ||_mu, 1).
    """

    q: np.ndarray
    weights: np.ndarray
    best_error: float
    scale: float


def evaluation_truth(instance: Instance) -> EvaluationTruth:
    """Compute exact Q^pi, d_mu, and the best achievable error for an instance."""
    q = q_pi(instance.mdp, instance.target, instance.gamma)
    weights = occupancy(instance.mdp, instance.behavior(), instance.horizon)
    theta_bar = best_fit(instance.features, weights, q)
    fitted = (instance.features.dense() @ theta_bar).reshape(q.shape)
    return EvaluationTruth(q=q, weights=weights,
                           best_error=weighted_norm(fitted - q, weights),
                           scale=max(weighted_norm(q, weights), 1.0))


def excess_error(estimate: np.ndarray, truth: EvaluationTruth) -> float:
    """Relative excess error of an estimate of Q^pi.

    (|| estimate - Q^pi ||_mu - || Phi theta-bar - Q^pi ||_mu) / max(|| Q^pi ||_mu, 1).
    With one-hot features the best error is zero and this is the plain
    relative error. Non-finite estimates return ``inf``.

    Args:
        estimate: ``(S, A)`` estimated action values.
        truth: Result of ``evaluation_truth``.

    Returns:
        Excess error; may be slightly negative from numerical error.
    """
    if not np.all(np.isfinite(estimate)):
        return float("inf")
    return (weighted_norm(estimate - truth.q, truth.weights) - truth.best_error) / truth.scale
