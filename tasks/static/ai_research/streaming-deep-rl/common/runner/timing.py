"""Measure how long a learner's step takes."""

from __future__ import annotations

import time

import jax
import numpy as np

from runner.compiled import CompiledLearner
from runner.specs import ActionSpec, ObservationSpec


def step_seconds(
    learner: CompiledLearner,
    obs: ObservationSpec,
    act: ActionSpec,
    steps: int = 2_000,
    warmup: int = 200,
) -> float:
    """Return the mean wall-clock time of one ``act`` plus one ``update``.

    The learner is fed random observations and unit rewards and its own
    actions; compilation and ``warmup`` steps are excluded from the timing.

    Args:
        learner: Compiled learner built for these shapes.
        obs: Presented observation shape.
        act: Presented action space.
        steps: Number of timed steps.
        warmup: Steps run before timing starts.

    Returns:
        Seconds per step.
    """
    rng = np.random.default_rng(0)
    observations = rng.standard_normal((64,) + obs.shape).astype(np.float32)
    state = learner.init(jax.random.PRNGKey(0))
    reward, flag = np.float32(1.0), np.bool_(False)

    def advance(count: int, state):
        for index in range(count):
            observation = observations[index % 64]
            action, state = learner.act(state, observation)
            action = np.asarray(action)
            state = learner.update(
                state,
                observation,
                action,
                reward,
                observations[(index + 1) % 64],
                flag,
                flag,
            )
        return state

    state = advance(warmup, state)
    start = time.perf_counter()
    state = advance(steps, state)
    jax.block_until_ready(state)
    return (time.perf_counter() - start) / steps
