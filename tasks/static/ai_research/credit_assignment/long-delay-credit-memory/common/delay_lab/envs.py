"""Vectorized environments for task instances, with an episode budget."""

from __future__ import annotations

import numpy as np

from delay_lab.families.base import State, put, take
from delay_lab.instance import Instance
from delay_lab.types import BudgetExhausted


class InstanceEnv:
    """``num_envs`` copies of an instance behind the ``VecEnv`` interface.

    Copies reset automatically when their episode ends. An episode ends when
    the latent model terminates it or after ``max_episode_steps`` steps. The
    environment also exposes the latent state for analysis (``latent``,
    ``decision_mask``, ``semantic_actions``); agents receive only the
    ``VecEnv`` methods.

    Args:
        instance: The instance to run.
        num_envs: Number of parallel copies.
        seed: Seed of initial states and reward noise.
        episode_budget: Finished episodes after which ``step`` raises
            ``BudgetExhausted``; ``None`` for no limit.
    """

    def __init__(self, instance: Instance, num_envs: int, seed: int, episode_budget: int | None = None) -> None:
        if num_envs < 1:
            raise ValueError("num_envs must be positive")
        self.instance = instance
        self.family = instance.family
        self.num_envs = num_envs
        self.episode_budget = episode_budget
        self.episodes_finished = 0
        self.rng = np.random.default_rng([seed, 17])
        self._encoding = instance.encoding()
        self._actions = instance.action_map()
        self._probs, self._initial = self.family.initial()
        self.latent: State = {}
        self._started = False
        self._steps_taken = np.zeros(num_envs, np.int64)
        self.last_mean_rewards = np.zeros(num_envs)

    def _sample(self, n: int) -> State:
        index = self.rng.choice(len(self._probs), size=n, p=self._probs)
        return take(self._initial, index)

    def _observe(self, state: State) -> np.ndarray:
        return self._encoding[self.family.symbols(state)]

    def reset(self) -> np.ndarray:
        """Start new episodes in every copy; unfinished episodes count as finished."""
        if self._started:
            self.episodes_finished += int(np.count_nonzero(self._steps_taken > 0))
        self.latent = self._sample(self.num_envs)
        self._steps_taken[:] = 0
        self._started = True
        return self._observe(self.latent)

    @property
    def exhausted(self) -> bool:
        """Whether the episode budget has been used."""
        return self.episode_budget is not None and self.episodes_finished >= self.episode_budget

    def semantic_actions(self, actions: np.ndarray) -> np.ndarray:
        """Validate agent actions and map them to the family's semantic actions."""
        actions = np.asarray(actions)
        if actions.shape != (self.num_envs,) or not np.issubdtype(actions.dtype, np.integer):
            raise ValueError(f"actions must be an integer array of shape ({self.num_envs},)")
        if actions.min(initial=0) < 0 or actions.max(initial=0) >= self.instance.num_actions:
            raise ValueError("action index out of range")
        return self._actions[actions]

    def decision_mask(self) -> np.ndarray:
        """Which copies are at the delayed decision point now."""
        return self.family.decision(self.latent)

    def step(self, actions: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Advance every copy one step; see ``delay_lab.types.VecEnv``."""
        if self.exhausted:
            raise BudgetExhausted(f"the budget of {self.episode_budget} episodes is used")
        semantic = self.semantic_actions(actions)
        if not self._started:
            self.reset()
        result = self.family.step(self.latent, semantic)
        noise = self.rng.standard_normal(self.num_envs)
        rewards = (result.mean_reward + result.reward_std * noise).astype(np.float32)
        self.last_mean_rewards = np.asarray(result.mean_reward, np.float64).copy()
        self._steps_taken += 1
        dones = result.terminal | (self._steps_taken >= self.instance.max_episode_steps)
        self.latent = result.state
        if dones.any():
            index = np.flatnonzero(dones)
            put(self.latent, index, self._sample(len(index)))
            self._steps_taken[index] = 0
            self.episodes_finished += len(index)
        return self._observe(self.latent), rewards, dones.astype(bool)
