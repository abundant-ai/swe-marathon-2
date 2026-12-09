"""Finite MDPs with sparse transitions, and the instance record built on them."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import scipy.sparse as sp


@dataclass(frozen=True)
class FiniteMDP:
    """A finite MDP whose transitions have at most K successors per pair.

    Terminal states are absorbing and have value zero. Transitions into a
    terminal state end the episode with discount 0. Rewards are the mean
    ``reward_mean[s, a]`` plus Gaussian noise with standard deviation
    ``reward_std[s, a]``.

    Attributes:
        successors: ``(S, A, K)`` int64 next-state indices.
        probs: ``(S, A, K)`` float64 probabilities; each ``[s, a]`` row sums to 1.
        reward_mean: ``(S, A)`` expected reward.
        reward_std: ``(S, A)`` reward noise standard deviation.
        terminal: ``(S,)`` bool, True for absorbing terminal states.
        start: ``(S,)`` start-state distribution; zero on terminal states.
    """

    successors: np.ndarray
    probs: np.ndarray
    reward_mean: np.ndarray
    reward_std: np.ndarray
    terminal: np.ndarray
    start: np.ndarray

    @property
    def num_states(self) -> int:
        """Number of states S, terminal states included."""
        return int(self.successors.shape[0])

    @property
    def num_actions(self) -> int:
        """Number of actions A."""
        return int(self.successors.shape[1])

    def validate(self) -> None:
        """Check shapes, probabilities, and terminal conventions.

        Called by ``Instance.validate`` when an instance is built.

        Raises:
            ValueError: Any table is inconsistent.
        """
        S, A, K = self.successors.shape
        if self.probs.shape != (S, A, K):
            raise ValueError("probs shape must match successors")
        if self.reward_mean.shape != (S, A) or self.reward_std.shape != (S, A):
            raise ValueError("reward tables must have shape (S, A)")
        if self.terminal.shape != (S,) or self.start.shape != (S,):
            raise ValueError("terminal and start must have shape (S,)")
        if np.any(self.successors < 0) or np.any(self.successors >= S):
            raise ValueError("successor index out of range")
        if np.any(self.probs < 0) or not np.allclose(self.probs.sum(-1), 1.0):
            raise ValueError("transition probabilities must be a distribution")
        if np.any(self.reward_std < 0):
            raise ValueError("reward noise must be nonnegative")
        if not np.isclose(self.start.sum(), 1.0) or np.any(self.start[self.terminal] > 0):
            raise ValueError("start must be a distribution over non-terminal states")
        if np.any(self.reward_mean[self.terminal] != 0):
            raise ValueError("terminal states must have zero reward")

    def transition_matrix(self, policy: np.ndarray) -> sp.csr_matrix:
        """Build the state-to-state matrix P_pi restricted to non-terminal targets.

        Used by the exact solvers. Transitions into terminal states are dropped,
        which encodes their zero value.

        Args:
            policy: ``(S, A)`` action probabilities.

        Returns:
            ``(S, S)`` sparse matrix with entries
            sum_a policy[s, a] * P(s' | s, a) for non-terminal s and s'.
        """
        S, A, K = self.successors.shape
        weights = policy[:, :, None] * self.probs
        rows = np.repeat(np.arange(S), A * K)
        cols = self.successors.reshape(-1)
        vals = weights.reshape(-1).copy()
        vals[self.terminal[cols]] = 0.0
        vals[np.repeat(self.terminal, A * K)] = 0.0
        return sp.csr_matrix((vals, (rows, cols)), shape=(S, S))

    def action_transition_matrix(self) -> sp.csr_matrix:
        """Build the (S*A)-by-S matrix of P(s' | s, a) for non-terminal pairs.

        Used to turn state values into action values. Rows are ordered as
        ``s * A + a``.

        Returns:
            Sparse ``(S*A, S)`` matrix; rows of terminal states and columns of
            terminal targets are zero.
        """
        S, A, K = self.successors.shape
        rows = np.repeat(np.arange(S * A), K)
        cols = self.successors.reshape(-1)
        vals = self.probs.reshape(-1).copy()
        vals[self.terminal[cols]] = 0.0
        vals[np.repeat(self.terminal, A * K)] = 0.0
        return sp.csr_matrix((vals, (rows, cols)), shape=(S * A, S))


@dataclass(frozen=True)
class FeatureMap:
    """Sparse state-action features: phi(s, a) = sum_j value[s, a, j] e_{index[s, a, j]}.

    Attributes:
        index: ``(S, A, k)`` int32 indices in ``[0, dim)``.
        value: ``(S, A, k)`` float64 values; zero on terminal states.
        dim: Feature dimension d.
        kind: Short name of the construction, e.g. ``"one_hot"`` or ``"tile"``.
    """

    index: np.ndarray
    value: np.ndarray
    dim: int
    kind: str

    @property
    def max_active(self) -> int:
        """Number of slots k per state-action pair."""
        return int(self.index.shape[-1])

    def dense(self) -> sp.csr_matrix:
        """Return the features as a sparse ``(S*A, d)`` matrix, rows ``s * A + a``."""
        S, A, k = self.index.shape
        rows = np.repeat(np.arange(S * A), k)
        return sp.csr_matrix(
            (self.value.reshape(-1), (rows, self.index.reshape(-1).astype(np.int64))),
            shape=(S * A, self.dim),
        )


@dataclass(frozen=True)
class Instance:
    """One environment instance: MDP, features, policies, and data settings.

    In evaluation mode the behavior policy is
    ``(1 - epsilon) * target + epsilon * explore``. In control mode the
    target is greedy with respect to the learner and the behavior policy is
    ``(1 - epsilon) * greedy + epsilon * explore``.

    Attributes:
        name: Human-readable identifier.
        family: Environment family name.
        params: Builder parameters, for records.
        mdp: The finite MDP.
        features: The feature map.
        target: ``(S, A)`` target policy pi for evaluation.
        explore: ``(S, A)`` exploration distribution mixed into the behavior.
        epsilon: Mixing weight of ``explore`` in the behavior policy.
        gamma: Discount factor.
        horizon: Maximum episode length; longer episodes are truncated.
        observation_noise: Standard deviation of the sensor noise that ``sample_episodes`` adds to
            every observed state's random-projection embedding (0 for none); see
            ``credit_lab.envs.with_sensor_noise``.
    """

    name: str
    family: str
    params: dict[str, object]
    mdp: FiniteMDP
    features: FeatureMap
    target: np.ndarray
    explore: np.ndarray
    epsilon: float
    gamma: float
    horizon: int
    notes: str = field(default="")
    observation_noise: float = 0.0

    def behavior(self, target: np.ndarray | None = None) -> np.ndarray:
        """Return the behavior policy mixed from a target and the exploration policy.

        Args:
            target: ``(S, A)`` policy to mix; defaults to ``self.target``. The
                runner passes the learner's greedy policy in control mode.

        Returns:
            ``(S, A)`` behavior probabilities.
        """
        base = self.target if target is None else target
        return (1.0 - self.epsilon) * base + self.epsilon * self.explore

    def validate(self) -> None:
        """Check that the MDP, features, and policies are mutually consistent.

        Called by every builder before returning an instance.

        Raises:
            ValueError: Any component is inconsistent.
        """
        self.mdp.validate()
        S, A = self.mdp.num_states, self.mdp.num_actions
        for name, pol in (("target", self.target), ("explore", self.explore)):
            if pol.shape != (S, A) or np.any(pol < 0) or not np.allclose(pol.sum(1), 1.0):
                raise ValueError(f"{name} must be an (S, A) policy")
        if np.any(self.behavior()[self.target > 0] <= 0):
            raise ValueError("behavior must cover the target policy")
        if self.features.index.shape[:2] != (S, A):
            raise ValueError("features must cover every state-action pair")
        if np.any(self.features.value[self.mdp.terminal] != 0):
            raise ValueError("terminal states must have zero features")
        if not (0.0 < self.gamma < 1.0) or not (0.0 <= self.epsilon <= 1.0) or self.horizon < 1:
            raise ValueError("gamma, epsilon, or horizon out of range")
        if not (np.isfinite(self.observation_noise) and self.observation_noise >= 0.0):
            raise ValueError("observation_noise must be a finite, nonnegative number")
