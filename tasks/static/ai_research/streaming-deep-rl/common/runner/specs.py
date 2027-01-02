"""Public types shared by learners and the runner."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal, NamedTuple

import numpy as np

State = Any  # A pytree of arrays: nested dicts, lists and tuples with array leaves.


@dataclass(frozen=True)
class ObservationSpec:
    """Shape of one observation; observations are always float32 arrays."""

    shape: tuple[int, ...]


@dataclass(frozen=True)
class ActionSpec:
    """Action space of a task.

    Discrete tasks set ``num_actions``; continuous tasks set ``shape``, ``low``
    and ``high`` (per-dimension bounds, float32, same shape as the action).
    """

    kind: Literal["discrete", "continuous"]
    num_actions: int | None = None
    shape: tuple[int, ...] | None = None
    low: np.ndarray | None = None
    high: np.ndarray | None = None


@dataclass(frozen=True)
class RunConfig:
    """Static settings of one run, known when the learner is built."""

    param_budget: int
    total_steps: int


class Learner(NamedTuple):
    """Three pure JAX functions that together define a streaming learner.

    ``init(key) -> state`` builds the initial state from a PRNG key.
    ``act(state, observation) -> (action, state)`` chooses an action.
    ``update(state, observation, action, reward, next_observation,
    terminated, truncated) -> state`` learns from one transition.
    """

    init: Callable[..., State]
    act: Callable[..., tuple[Any, State]]
    update: Callable[..., State]
