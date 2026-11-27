"""Bind the upstream transition to the starter's identical Flax state types."""

import sys

import jax
import jax.numpy as jnp
from expedition import state as schema
from expedition.api import PARAMS, STATIC

sys.modules["craftax.craftax.craftax_state"] = schema
from craftax.craftax.game_logic import craftax_step, is_game_over


def step(
    key: jax.Array, state: schema.EnvState, action: jax.Array
) -> tuple[schema.EnvState, jax.Array, jax.Array]:
    """Play a turn with the pinned upstream implementation.

    Args:
        key: The replay's independent key for this turn.
        state: Current world in the supplied state schema.
        action: One scalar action ID.

    Returns:
        The final state for the turn, its reward and its terminal flag.
    """
    after, reward = craftax_step(key, state, action, PARAMS, STATIC)
    return after, jnp.float32(reward), is_game_over(after, PARAMS, STATIC)
