"""Exploration: how the action actually sent to the task is chosen.

Continuous control uses the Gaussian policy itself.  Discrete control uses
epsilon-greedy on the action values with a schedule that anneals towards a
small floor: the anneal is expressed through the run's own step count, which is
the only schedule information a streaming learner is entitled to.
"""

from __future__ import annotations

import jax
import jax.numpy as jnp

from . import config as C


def epsilon(step, total_steps):
    """The exploration rate for a given step of a run of ``total_steps``."""
    fraction = jnp.minimum(step / jnp.float32(C.EPSILON_DECAY_STEPS), 1.0)
    return jnp.float32(C.EPSILON_START) + fraction * jnp.float32(
        C.EPSILON_END - C.EPSILON_START
    )


def epsilon_greedy(values, key, rate):
    """Sample the best action with probability ``1 - rate`` and a uniform one otherwise."""
    greedy = jnp.argmax(values)
    key, sub = jax.random.split(key)
    uniform = jax.random.randint(sub, (), 0, values.shape[0])
    explore = jax.random.uniform(key, ()) < rate
    return jnp.where(explore, uniform, greedy).astype(jnp.int32)
