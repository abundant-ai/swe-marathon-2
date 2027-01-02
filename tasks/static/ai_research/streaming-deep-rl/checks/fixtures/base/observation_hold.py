"""Hold the last received observation while observations are dropped out."""

from __future__ import annotations

import jax.numpy as jnp
from runner.specs import Learner, ObservationSpec

HELD = "held_observation"


def hold_observations(base: Learner, obs: ObservationSpec) -> Learner:
    """Wrap a learner so that an all-zero observation is replaced by the last one received.

    The wrapped learner never sees a dropped-out observation: it acts on, and
    learns from, the most recent observation that actually arrived. The state
    gains one entry, ``held_observation``, of the observation's shape.

    Args:
        base: The learner to wrap.
        obs: Presented observation shape.

    Returns:
        A learner with the same interface as ``base``.
    """

    def init(key):
        return {**base.init(key), HELD: jnp.zeros(obs.shape, jnp.float32)}

    def inner(state):
        return {name: value for name, value in state.items() if name != HELD}

    def received(observation, held):
        return jnp.where(jnp.any(observation != 0), observation, held)

    def act(state, observation):
        seen = received(observation, state[HELD])
        action, new = base.act(inner(state), seen)
        return action, {**new, HELD: seen}

    def update(
        state, observation, action, reward, next_observation, terminated, truncated
    ):
        held = state[HELD]
        following = received(next_observation, held)
        new = base.update(
            inner(state), held, action, reward, following, terminated, truncated
        )
        return {**new, HELD: held}

    return Learner(init, act, update)
