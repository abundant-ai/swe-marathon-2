"""An instance: a family with its observation encoding, action order, and episode bound."""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Any

import numpy as np

from delay_lab.families import ExactQuantities, Family, Twin, build_family
from delay_lab.types import TaskSpec

MIN_OBS_DIM, MAX_OBS_DIM = 8, 64
MAX_ACTIONS = 8
MAX_PADDING = 0.2


@dataclass(frozen=True)
class Instance:
    """A runnable task instance.

    Attributes:
        family: The latent model.
        seed: Seed of the observation encoding and the action order.
        obs_dim: Observation length, 8 to 64.
        num_actions: Number of agent actions, from the family's minimum to 8.
        max_episode_steps: The episode bound shown to agents; at least the
            family's time limit.
        name: Optional label.
    """

    family: Family
    seed: int
    obs_dim: int
    num_actions: int
    max_episode_steps: int
    name: str = ""

    def __post_init__(self) -> None:
        if not MIN_OBS_DIM <= self.obs_dim <= MAX_OBS_DIM:
            raise ValueError(f"obs_dim must be in [{MIN_OBS_DIM}, {MAX_OBS_DIM}]")
        if not self.family.num_semantic_actions <= self.num_actions <= MAX_ACTIONS:
            raise ValueError(f"num_actions must be in [{self.family.num_semantic_actions}, {MAX_ACTIONS}]")
        if self.max_episode_steps < self.family.exact().time_limit:
            raise ValueError("max_episode_steps is below the family's time limit")

    @staticmethod
    def create(family: Family, seed: int, obs_dim: int | None = None, num_actions: int | None = None,
               padding: float | None = None, name: str = "") -> Instance:
        """Build an instance, drawing any unspecified option from ``seed``.

        Args:
            family: The latent model.
            seed: Seed of the encoding, the action order, and unspecified options.
            obs_dim: Observation length; drawn from 8..64 if ``None``.
            num_actions: Action count; drawn from the family minimum..8 if ``None``.
            padding: Fraction by which ``max_episode_steps`` exceeds the time
                limit; drawn from [0, 0.2] if ``None``.
            name: Optional label.
        """
        rng = np.random.default_rng([seed, 7])
        obs_dim = int(rng.integers(MIN_OBS_DIM, MAX_OBS_DIM + 1)) if obs_dim is None else obs_dim
        low = family.num_semantic_actions
        num_actions = int(rng.integers(low, MAX_ACTIONS + 1)) if num_actions is None else num_actions
        padding = float(rng.uniform(0.0, MAX_PADDING)) if padding is None else padding
        bound = math.ceil(family.exact().time_limit * (1.0 + padding))
        return Instance(family, seed, obs_dim, num_actions, bound, name)

    def exact(self) -> ExactQuantities:
        """Exact quantities of the latent model."""
        return self.family.exact()

    def encoding(self) -> np.ndarray:
        """Observation vector of each symbol, shape ``(num_symbols, obs_dim)`` float32."""
        rng = np.random.default_rng([self.seed, 11])
        return (rng.standard_normal((self.family.num_symbols, self.obs_dim)) / math.sqrt(self.obs_dim)).astype(
            np.float32)

    def action_map(self) -> np.ndarray:
        """Semantic action taken by each agent action index, shape ``(num_actions,)``."""
        perm = np.random.default_rng([self.seed, 13]).permutation(self.num_actions)
        return np.where(perm < self.family.num_semantic_actions, perm, self.family.wait_action).astype(np.int64)

    def agent_action(self, semantic: int) -> int:
        """The agent action index that performs a semantic action (the first, if several do)."""
        return int(np.flatnonzero(self.action_map() == semantic)[0])

    def spec(self, num_envs: int, episode_budget: int) -> TaskSpec:
        """The ``TaskSpec`` an agent receives for this instance."""
        return TaskSpec(self.num_actions, self.obs_dim, self.max_episode_steps, num_envs, episode_budget)

    def twin(self, kind: Twin) -> Instance:
        """The memory or credit twin, with the same encoding seed, action order, and padding ratio."""
        family = self.family.twin(kind)
        ratio = self.max_episode_steps / self.family.exact().time_limit
        bound = max(family.exact().time_limit, math.ceil(family.exact().time_limit * ratio))
        num_actions = max(self.num_actions, family.num_semantic_actions)
        return replace(self, family=family, max_episode_steps=bound, num_actions=num_actions,
                       name=f"{self.name}:{kind}" if self.name else "")

    def to_dict(self) -> dict[str, Any]:
        """JSON-ready description; :meth:`from_dict` rebuilds the same instance."""
        return {"family": self.family.name, "params": self.family.params, "seed": self.seed,
                "obs_dim": self.obs_dim, "num_actions": self.num_actions,
                "max_episode_steps": self.max_episode_steps, "name": self.name}

    @staticmethod
    def from_dict(data: dict[str, Any]) -> Instance:
        """Rebuild an instance from :meth:`to_dict` output."""
        family = build_family(data["family"], dict(data["params"]))
        return Instance(family, int(data["seed"]), int(data["obs_dim"]), int(data["num_actions"]),
                        int(data["max_episode_steps"]), str(data.get("name", "")))
