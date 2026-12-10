"""The task pool and thin adapters that give every task the same interface."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import numpy as np

from runner.profile import DEVELOPMENT, MINATAR, MINATAR_STEPS, MUJOCO, MUJOCO_STEPS
from runner.specs import ActionSpec, ObservationSpec

__all__ = ["DEVELOPMENT", "MINATAR", "MUJOCO", "make_task"]

MINATAR_EPISODE_LIMIT = 5_000


@dataclass(frozen=True)
class StepResult:
    """Outcome of one environment step."""

    observation: np.ndarray
    reward: float
    terminated: bool
    truncated: bool


class Task(Protocol):
    """A control task with float32 observations."""

    name: str
    observation_spec: ObservationSpec
    action_spec: ActionSpec
    default_steps: int

    def reset(self, seed: int | None = None) -> np.ndarray: ...

    def step(self, action: np.ndarray | int) -> StepResult: ...


class MujocoTask:
    """A Gymnasium MuJoCo ``-v4`` task with bounded continuous actions."""

    def __init__(self, name: str) -> None:
        """Create the simulator for ``name`` (one of ``MUJOCO``)."""
        import gymnasium

        self.name = name
        self._env = gymnasium.make(f"{name}-v4")
        space = self._env.action_space
        self.observation_spec = ObservationSpec(
            tuple(self._env.observation_space.shape)
        )
        self.action_spec = ActionSpec(
            kind="continuous",
            shape=tuple(space.shape),
            low=space.low.astype(np.float32),
            high=space.high.astype(np.float32),
        )
        self.default_steps = MUJOCO_STEPS

    def reset(self, seed: int | None = None) -> np.ndarray:
        """Start a new episode and return its first observation."""
        observation, _ = self._env.reset(seed=seed)
        return observation.astype(np.float32)

    def step(self, action: np.ndarray | int) -> StepResult:
        """Apply a float32 action of the task's action shape."""
        observation, reward, terminated, truncated, _ = self._env.step(
            np.asarray(action)
        )
        return StepResult(
            observation.astype(np.float32),
            float(reward),
            bool(terminated),
            bool(truncated),
        )


class MinAtarTask:
    """A MinAtar game with 10x10xC observations and the full six-action set."""

    def __init__(self, name: str) -> None:
        """Create the game ``name`` (one of ``MINATAR``)."""
        from minatar import Environment

        self.name = name
        self._env = Environment(
            {"SpaceInvaders": "space_invaders"}.get(name, name.lower())
        )
        self._steps = 0
        self.observation_spec = ObservationSpec(tuple(self._env.state_shape()))
        self.action_spec = ActionSpec(
            kind="discrete", num_actions=self._env.num_actions()
        )
        self.default_steps = MINATAR_STEPS

    def reset(self, seed: int | None = None) -> np.ndarray:
        """Start a new episode; a seed reseeds the game's random generator."""
        if seed is not None:
            self._env.seed(seed)
        self._env.reset()
        self._steps = 0
        return self._env.state().astype(np.float32)

    def step(self, action: np.ndarray | int) -> StepResult:
        """Apply an integer action in ``[0, 6)``; episodes are cut at 5,000 steps."""
        reward, terminated = self._env.act(int(action))
        self._steps += 1
        truncated = not terminated and self._steps >= MINATAR_EPISODE_LIMIT
        return StepResult(
            self._env.state().astype(np.float32),
            float(reward),
            bool(terminated),
            truncated,
        )


def make_task(name: str) -> Task:
    """Build a task from the pool by name.

    Args:
        name: A member of ``MUJOCO`` or ``MINATAR``.

    Returns:
        A fresh task; call ``reset`` before the first ``step``.

    Raises:
        KeyError: ``name`` is not in the pool.
    """
    if name in MUJOCO:
        return MujocoTask(name)
    if name in MINATAR:
        return MinAtarTask(name)
    raise KeyError(f"unknown task {name!r}; pool is {MUJOCO + MINATAR}")
