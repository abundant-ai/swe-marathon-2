"""Finite episodic MDPs, policies, and problem instances.

Transitions are stored sparsely: each state-action pair has ``K`` successor
slots with a next state, a probability, and a mean reward. The next state -1
means termination. Every reward also receives zero-mean Gaussian noise with
standard deviation ``noise``.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Literal

import numpy as np

Mode = Literal["evaluation", "control"]
TERMINAL = -1
MAX_HORIZON = 1500


@dataclass(frozen=True)
class FiniteMDP:
    """A finite episodic MDP with exposed tables.

    Attributes:
        next_state: int64 ``(S, A, K)``; successor of each slot, -1 for termination.
        prob: float64 ``(S, A, K)``; slot probabilities, summing to 1 over K.
            Unused slots have probability 0.
        reward: float64 ``(S, A, K)``; mean reward of each slot's transition.
        noise: Standard deviation of the Gaussian noise added to every reward.
        gamma: Discount factor in (0, 1).
        start: float64 ``(S,)``; start-state distribution.
        horizon: Episodes are cut after this many transitions; the last
            discount then stays gamma and learners bootstrap.
        name: Free-form label.
    """

    next_state: np.ndarray
    prob: np.ndarray
    reward: np.ndarray
    noise: float
    gamma: float
    start: np.ndarray
    horizon: int = MAX_HORIZON
    name: str = ""

    def __post_init__(self) -> None:
        S, A, K = self.next_state.shape
        if self.prob.shape != (S, A, K) or self.reward.shape != (S, A, K) or self.start.shape != (S,):
            raise ValueError("inconsistent table shapes")
        if np.any(self.next_state < TERMINAL) or np.any(self.next_state >= S):
            raise ValueError("next_state out of range")
        if not np.allclose(self.prob.sum(axis=2), 1.0) or np.any(self.prob < 0):
            raise ValueError("transition probabilities must be nonnegative and sum to 1")
        if not np.isclose(self.start.sum(), 1.0) or np.any(self.start < 0):
            raise ValueError("start distribution must sum to 1")
        if not 0.0 < self.gamma < 1.0 or self.noise < 0 or not 1 <= self.horizon <= MAX_HORIZON:
            raise ValueError("gamma, noise or horizon out of range")

    @property
    def num_states(self) -> int:
        """Number of non-terminal states S."""
        return int(self.next_state.shape[0])

    @property
    def num_actions(self) -> int:
        """Number of actions A, the same in every state."""
        return int(self.next_state.shape[1])

    def expected_reward(self) -> np.ndarray:
        """Mean one-step reward r(x, a), shape ``(S, A)``."""
        return (self.prob * self.reward).sum(axis=2)

    def dense_transitions(self) -> np.ndarray:
        """Transition tensor P(x' | x, a) of shape ``(S, A, S + 1)``; column S is termination."""
        S, A, _ = self.next_state.shape
        dense = np.zeros((S, A, S + 1))
        target = np.where(self.next_state == TERMINAL, S, self.next_state)
        for k in range(self.next_state.shape[2]):
            np.add.at(dense, (np.arange(S)[:, None], np.arange(A)[None, :], target[:, :, k]), self.prob[:, :, k])
        return dense

    def is_acyclic(self) -> bool:
        """Whether every positive-probability transition goes to a higher-numbered state or terminates."""
        S = self.num_states
        source = np.broadcast_to(np.arange(S)[:, None, None], self.next_state.shape)
        used = self.prob > 0
        return bool(np.all((self.next_state[used] == TERMINAL) | (self.next_state[used] > source[used])))

    def with_gamma(self, gamma: float) -> FiniteMDP:
        """The same MDP with another discount."""
        return replace(self, gamma=float(gamma))


def from_dense(P: np.ndarray, R: np.ndarray, gamma: float, start: np.ndarray | None = None,
               noise: float = 0.0, horizon: int = MAX_HORIZON, name: str = "") -> FiniteMDP:
    """Build an MDP from dense tables.

    Args:
        P: ``(S, A, S + 1)`` transition probabilities; the last column is termination.
        R: ``(S, A, S + 1)`` mean rewards of each transition (ignored where P is 0).
        gamma: Discount factor.
        start: Start distribution over the S states; uniform when omitted.
        noise: Reward noise standard deviation.
        horizon: Episode cap.
        name: Label.

    Returns:
        A ``FiniteMDP`` with one successor slot per possible next state.
    """
    P = np.asarray(P, dtype=np.float64)
    R = np.asarray(R, dtype=np.float64)
    S, A, S1 = P.shape
    if S1 != S + 1 or R.shape != P.shape:
        raise ValueError("P and R must have shape (S, A, S + 1)")
    nxt = np.broadcast_to(np.append(np.arange(S), TERMINAL), (S, A, S + 1)).astype(np.int64).copy()
    begin = np.full(S, 1.0 / S) if start is None else np.asarray(start, dtype=np.float64)
    return FiniteMDP(nxt, P.copy(), np.where(P > 0, R, 0.0), float(noise), float(gamma), begin, horizon, name)


def greedy(Q: np.ndarray) -> np.ndarray:
    """Greedy policy of an ``(S, A)`` table, splitting ties evenly; shape ``(S, A)``."""
    best = Q == Q.max(axis=1, keepdims=True)
    return best / best.sum(axis=1, keepdims=True)


def epsilon_soft(policy: np.ndarray, base: np.ndarray, epsilon: float) -> np.ndarray:
    """Mixture ``(1 - epsilon) * policy + epsilon * base`` of two ``(S, A)`` policies."""
    return (1.0 - epsilon) * policy + epsilon * base


@dataclass(frozen=True)
class Instance:
    """An MDP with the policies of one problem.

    In evaluation mode the target policy is ``target`` and the behavior policy
    is ``epsilon_soft(target, base, epsilon)``. In control mode the target is
    the greedy policy of the current Q and the behavior is the same mixture
    with that greedy policy.

    Attributes:
        mdp: The environment.
        target: ``(S, A)`` target policy for evaluation mode (also used as a
            reference policy in control).
        base: ``(S, A)`` exploration distribution mixed in by epsilon; it may
            favor some actions.
        epsilon: Exploration weight in [0, 1].
        family: Builder name.
        params: Builder arguments, for records.
    """

    mdp: FiniteMDP
    target: np.ndarray
    base: np.ndarray
    epsilon: float
    family: str = ""
    params: dict = field(default_factory=dict)

    def behavior(self, Q: np.ndarray | None = None, mode: Mode = "evaluation") -> np.ndarray:
        """Behavior policy ``(S, A)``: around the target in evaluation, around greedy(Q) in control."""
        if mode == "control":
            return epsilon_soft(greedy(np.zeros_like(self.target) if Q is None else Q), self.base, self.epsilon)
        return epsilon_soft(self.target, self.base, self.epsilon)

    def policy(self, Q: np.ndarray | None = None, mode: Mode = "evaluation") -> np.ndarray:
        """Target policy ``(S, A)``: fixed in evaluation, greedy(Q) in control."""
        if mode == "control":
            return greedy(np.zeros_like(self.target) if Q is None else Q)
        return self.target
