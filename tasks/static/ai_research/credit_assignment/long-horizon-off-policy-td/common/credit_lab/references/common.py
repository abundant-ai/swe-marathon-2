"""Per-step helpers shared by the reference learners."""

from __future__ import annotations

import numpy as np

from ..exact import greedy
from ..types import Episode, Mode, sparse_dot


def step_target(episode: Episode, t: int, q_row: np.ndarray, mode: Mode) -> np.ndarray:
    """Target policy at step t: recorded pi in evaluation, greedy in control.

    Args:
        episode: The episode.
        t: Step index in ``[0, T]``.
        q_row: ``(A,)`` current action values at x_t, used in control.
        mode: Learning mode.

    Returns:
        ``(A,)`` probabilities.
    """
    if mode == "evaluation":
        assert episode.target_probs is not None
        return episode.target_probs[t]
    return greedy(q_row)


def ratio(episode: Episode, t: int, pi_t: np.ndarray) -> float:
    """Importance ratio pi(a_t | x_t) / mu(a_t | x_t) for step t < T."""
    a = episode.actions[t]
    return float(pi_t[a] / episode.behavior_probs[t, a])


def q_row(episode: Episode, t: int, theta: np.ndarray) -> np.ndarray:
    """Current action values ``(A,)`` at x_t."""
    return sparse_dot(episode.feature_index[t], episode.feature_value[t], theta)


def td_error(episode: Episode, t: int, theta: np.ndarray, mode: Mode) -> tuple[float, np.ndarray]:
    """Expected-target TD error at step t, and the next state's target policy.

    delta_t = r_t + gamma_t * sum_a pi(a | x_{t+1}) Q(x_{t+1}, a) - Q(x_t, a_t).

    Args:
        episode: The episode.
        t: Step index in ``[0, T)``.
        theta: Current weights.
        mode: Learning mode.

    Returns:
        ``(delta, pi_next)`` where ``pi_next`` is ``(A,)``.
    """
    a = episode.actions[t]
    q_now = sparse_dot(episode.feature_index[t, a], episode.feature_value[t, a], theta)
    q_next = q_row(episode, t + 1, theta)
    pi_next = step_target(episode, t + 1, q_next, mode)
    return float(episode.rewards[t] + episode.discounts[t] * pi_next @ q_next - q_now), pi_next


def expected_features(episode: Episode, t: int, pi_t: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Sparse form of phi-bar(x_t) = sum_a pi(a | x_t) phi(x_t, a).

    Returns:
        ``(index, value)``, each of length ``A * k``.
    """
    return (episode.feature_index[t].reshape(-1),
            (episode.feature_value[t] * pi_t[:, None]).reshape(-1))


class LinearLearner:
    """Base class holding the weight vector and the value function.

    Subclasses implement ``update``. ``q_values`` never changes state.
    """

    def __init__(self, feature_dim: int, mode: Mode) -> None:
        """Create zero weights of dimension ``feature_dim`` for ``mode``."""
        self.theta = np.zeros(feature_dim)
        self.mode = mode

    def q_values(self, feature_index: np.ndarray, feature_value: np.ndarray) -> np.ndarray:
        """Return phi . theta for sparse features of shape (..., A, k)."""
        return sparse_dot(feature_index, feature_value, self.theta)
