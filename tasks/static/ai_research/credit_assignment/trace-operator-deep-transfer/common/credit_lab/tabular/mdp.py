"""Finite MDPs with sparse successor tables, and the instance record."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

import numpy as np

from credit_lab.types import EnvSpec

Mode = Literal["evaluation", "control"]


@dataclass(frozen=True)
class TabularMDP:
    """A finite MDP where each state-action pair has K possible successors.

    Attributes:
        next_states: ``(S, A, K)`` int successor states.
        next_probs: ``(S, A, K)`` successor probabilities; each ``[s, a]`` row sums to 1.
        rewards: ``(S, A, K)`` mean reward of each transition.
        terminal: ``(S, A, K)`` bool, True if the transition ends the episode.
        initial: ``(S,)`` start-state distribution.
        reward_noise: Standard deviation of Gaussian noise added to every reward.
    """

    next_states: np.ndarray
    next_probs: np.ndarray
    rewards: np.ndarray
    terminal: np.ndarray
    initial: np.ndarray
    reward_noise: float = 0.0

    @property
    def num_states(self) -> int:
        """Number of states S."""
        return int(self.next_states.shape[0])

    @property
    def num_actions(self) -> int:
        """Number of actions A."""
        return int(self.next_states.shape[1])

    def validate(self) -> None:
        """Check shapes, probabilities, and successor ranges.

        Raises:
            ValueError: Any table is inconsistent.
        """
        S, A, K = self.next_states.shape
        for name in ("next_probs", "rewards", "terminal"):
            if getattr(self, name).shape != (S, A, K):
                raise ValueError(f"{name} has shape {getattr(self, name).shape}, expected {(S, A, K)}")
        if self.initial.shape != (S,) or not np.isclose(self.initial.sum(), 1.0):
            raise ValueError("initial must be a distribution over states")
        if not np.allclose(self.next_probs.sum(-1), 1.0) or (self.next_probs < 0).any():
            raise ValueError("next_probs rows must be distributions")
        if self.next_states.min() < 0 or self.next_states.max() >= S:
            raise ValueError("successor out of range")


@dataclass(frozen=True)
class TabularInstance:
    """One tabular problem: an MDP, a discount, policies, and where decisions are made.

    Attributes:
        name: Identifier, for example ``"key_door-L50"``.
        family: ``key_door``, ``umbrella``, ``discount_chain``, or ``sparse_random``.
        params: The parameters the instance was built from.
        mdp: The MDP.
        gamma: Discount factor.
        mode: ``evaluation`` (fixed target π) or ``control`` (greedy target).
        target: ``(S, A)`` target policy in evaluation mode, else ``None``.
        explore: ``(S, A)`` exploration distribution mixed into the behavior policy.
        epsilon: Weight of ``explore`` in the behavior policy.
        decision_states: States where the decision that matters is made.
    """

    name: str
    family: str
    params: dict
    mdp: TabularMDP
    gamma: float
    mode: Mode
    target: np.ndarray | None
    explore: np.ndarray
    epsilon: float
    decision_states: np.ndarray = field(default_factory=lambda: np.zeros(1, dtype=np.int64))

    @property
    def spec(self) -> EnvSpec:
        """The ``EnvSpec`` the operator sees: one-hot states and features."""
        S = self.mdp.num_states
        return EnvSpec(num_actions=self.mdp.num_actions, obs_shape=(S,), feature_dim=S, gamma=float(self.gamma))

    def behavior(self) -> np.ndarray:
        """``(S, A)`` behavior policy in evaluation mode: (1 − ε) π + ε explore.

        Raises:
            ValueError: Called on a control instance, whose behavior depends on Q.
        """
        if self.target is None:
            raise ValueError("control instances have no fixed behavior policy")
        return (1.0 - self.epsilon) * self.target + self.epsilon * self.explore
