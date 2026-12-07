"""Public interface types shared by environments, agents, and the driver.

An agent package receives a :class:`TaskSpec` and a :class:`VecEnv` and returns
an object that satisfies :class:`Policy`. Nothing in this module identifies the
task family, the instance, or its exact quantities.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

import numpy as np


@dataclass(frozen=True)
class TaskSpec:
    """What an agent may know about the instance it trains on.

    Attributes:
        num_actions: Number of discrete actions, from 2 to 8. Action indices
            run from 0 to ``num_actions - 1``; their meaning is instance-specific.
        obs_dim: Length of each observation vector, from 8 to 64.
        max_episode_steps: An upper bound on the episode length. Episodes can
            end earlier, and the bound may exceed the longest possible episode.
        num_envs: Number of parallel copies the environment handle runs.
        episode_budget: Number of finished episodes after which ``VecEnv.step``
            raises :class:`BudgetExhausted`.
    """

    num_actions: int
    obs_dim: int
    max_episode_steps: int
    num_envs: int
    episode_budget: int


class BudgetExhausted(RuntimeError):
    """Raised by ``VecEnv.step`` once the episode budget has been used."""


@runtime_checkable
class VecEnv(Protocol):
    """``num_envs`` copies of one instance, reset automatically when an episode ends.

    ``reset()`` starts a new episode in every copy and returns the first
    observations, shape ``(num_envs, obs_dim)`` float32. Episodes left
    unfinished by ``reset`` count as finished toward the budget.

    ``step(actions)`` takes int64 actions of shape ``(num_envs,)`` and returns
    ``(observations, rewards, dones)`` with shapes ``(num_envs, obs_dim)``
    float32, ``(num_envs,)`` float32 and ``(num_envs,)`` bool. ``rewards[i]``
    and ``dones[i]`` belong to the step just taken; when ``dones[i]`` is true,
    ``observations[i]`` is the first observation of the copy's next episode.
    Once the number of finished episodes reaches ``episode_budget``, the next
    call raises :class:`BudgetExhausted`.
    """

    num_envs: int

    def reset(self) -> np.ndarray:
        """Start new episodes in every copy and return their first observations."""
        ...

    def step(self, actions: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Advance every copy by one step."""
        ...


@runtime_checkable
class Policy(Protocol):
    """A trained policy, run without further learning."""

    def reset(self, num_envs: int) -> None:
        """Start new episodes in ``num_envs`` parallel copies and clear per-episode state."""
        ...

    def step(self, observations: np.ndarray, prev_actions: np.ndarray,
             prev_rewards: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Return actions ``(N,)`` int64 and action values ``(N, A)`` float32.

        ``prev_actions`` is -1 and ``prev_rewards`` is 0 at the first step of
        an episode. A copy whose episode has ended starts its next episode at
        the following call, with ``prev_actions`` -1 again.
        """
        ...
