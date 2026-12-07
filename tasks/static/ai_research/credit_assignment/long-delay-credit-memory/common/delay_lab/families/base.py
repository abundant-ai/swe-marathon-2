"""The latent model every task family implements.

A family is a finite, episodic POMDP with deterministic dynamics given its
initial latent state. Randomness enters in two places only: the initial state
(the cue, the delay drawn for the episode) and zero-mean or fixed-variance
Gaussian reward noise. Every method works on batches: a latent state is a dict
of equally long int64 arrays, one entry per copy, and always holds the time
step ``t``.

Semantic actions are the family's own action meanings (east, pickup, switch 3,
...). An instance maps the agent's action indices onto them; indices beyond
``num_semantic_actions`` act as ``wait_action``.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np

State = dict[str, np.ndarray]
Twin = Literal["none", "memory", "credit"]


@dataclass(frozen=True)
class StepResult:
    """One batched latent transition.

    Attributes:
        state: Next latent states (meaningless where ``terminal``).
        mean_reward: Expected reward of the step, float64.
        reward_std: Standard deviation of the Gaussian noise added to it.
        terminal: Whether the episode ended with this step, including a
            time-out at the family's time limit.
    """

    state: State
    mean_reward: np.ndarray
    reward_std: np.ndarray
    terminal: np.ndarray


@dataclass(frozen=True)
class ExactQuantities:
    """Exact quantities of an instance, computed on its latent model.

    Attributes:
        optimal_return: R*, the optimal expected undiscounted return.
        chance_return: R_chance, the best expected return when the delayed
            decision is made uniformly at random over its options and every
            other action is optimal.
        memory_length: Largest number of most recent observations (with the
            actions taken before them) needed to determine the optimal action
            values Q*, over histories the optimal policy reaches.
        policy_memory_length: The same for the set of optimal actions only.
        credit_length: Largest credit-assignment length over histories the
            optimal policy reaches: the smallest k such that the actions with
            the best expected k-step reward sum (acting optimally afterwards)
            are all optimal (Ni et al. 2023, Definition 2).
        decision_gap: Q*(h, best option) minus the best Q* of another option
            at the delayed decision, on the optimal path.
        optimal_length: Number of steps of the longest optimal episode.
        time_limit: Longest possible episode under any behavior.
    """

    optimal_return: float
    chance_return: float
    memory_length: int
    policy_memory_length: int
    credit_length: int
    decision_gap: float
    optimal_length: int
    time_limit: int

    def normalized(self, value: float) -> float:
        """Map an expected return onto the scale chance = 0, optimal = 1."""
        return (value - self.chance_return) / (self.optimal_return - self.chance_return)


class Family(ABC):
    """Base class of the task families.

    Subclasses are frozen dataclasses holding the family parameters; ``params``
    returns them as a JSON-ready dict so an instance can be rebuilt by
    :func:`delay_lab.families.build_family`.
    """

    name: str = ""

    @property
    @abstractmethod
    def params(self) -> dict[str, Any]:
        """The constructor arguments, JSON-ready."""

    @property
    @abstractmethod
    def num_semantic_actions(self) -> int:
        """Fewest actions an instance of this family can have."""

    @property
    @abstractmethod
    def wait_action(self) -> int:
        """Semantic action taken by action indices beyond ``num_semantic_actions``."""

    @property
    @abstractmethod
    def num_symbols(self) -> int:
        """Number of distinct observation symbols."""

    @abstractmethod
    def initial(self) -> tuple[np.ndarray, State]:
        """Every initial latent state with its probability (probabilities sum to 1)."""

    @abstractmethod
    def step(self, state: State, actions: np.ndarray) -> StepResult:
        """Apply semantic ``actions`` to a batch of non-terminal ``state``."""

    @abstractmethod
    def symbols(self, state: State) -> np.ndarray:
        """Observation symbol of each latent state."""

    @abstractmethod
    def decision(self, state: State) -> np.ndarray:
        """Whether each latent state is the delayed decision point."""

    @abstractmethod
    def decision_options(self) -> tuple[int, ...]:
        """Semantic actions that make up the delayed decision."""

    @abstractmethod
    def correct_option(self, state: State) -> np.ndarray:
        """The optimal decision option at each latent state (meaningful at decision points)."""

    @abstractmethod
    def cue(self, state: State) -> np.ndarray:
        """The cue of each episode, or -1 for families without one."""

    @abstractmethod
    def exact(self) -> ExactQuantities:
        """Exact quantities from the closed-form analysis of this family."""

    @abstractmethod
    def twin(self, kind: Twin) -> Family:
        """The memory twin or the credit twin of this instance (``none`` returns itself)."""


def take(state: State, index: np.ndarray) -> State:
    """Select copies of a batched latent state by index or mask; returns new arrays."""
    return {key: value[index] for key, value in state.items()}


def put(state: State, index: np.ndarray, values: State) -> None:
    """Overwrite copies of ``state`` in place with ``values`` at ``index``."""
    for key, value in values.items():
        state[key][index] = value
