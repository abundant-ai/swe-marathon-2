"""The game as the learner meets it: Craftax, seen as pixels.

Craftax's step function and rewards are used unchanged. The learner's only
input is Craftax's own picture of the player's view and inventory. An episode
ends when the game says so, which includes the step cap in the game's
settings; the environment then restarts on the same level.
"""

from __future__ import annotations

import functools
from typing import NamedTuple

import jax
import jax.numpy as jnp
from craftax.craftax.constants import (
    BLOCK_PIXEL_SIZE_AGENT,
    INVENTORY_OBS_HEIGHT,
    OBS_DIM,
    Action,
)
from craftax.craftax.craftax_state import EnvParams, EnvState, StaticEnvParams
from craftax.craftax.game_logic import craftax_step, is_game_over

from craftax_teacher.fast_render import make_fast_pixel_renderer

NUM_ACTIONS = len(Action)
OBS_SHAPE = (
    (OBS_DIM[0] + INVENTORY_OBS_HEIGHT) * BLOCK_PIXEL_SIZE_AGENT,
    OBS_DIM[1] * BLOCK_PIXEL_SIZE_AGENT,
    3,
)


class StepResult(NamedTuple):
    """What one environment step produced.

    Attributes:
        obs: Picture of the state the learner acts in next.
        state: That state: the level's first state when the episode ended.
        reward: The game's reward for the step.
        done: True when the step ended the episode.
        achievements: Achievements unlocked in the episode up to this step.
    """

    obs: jax.Array
    state: EnvState
    reward: jax.Array
    done: jax.Array
    achievements: jax.Array


@functools.cache
def _renderer(block_pixels: int):
    """Return the pixel renderer for one tile size, built once."""
    with jax.ensure_compile_time_eval():
        return make_fast_pixel_renderer(block_pixels)


def render(state: EnvState, block_pixels: int = BLOCK_PIXEL_SIZE_AGENT) -> jax.Array:
    """Draw one state as Craftax draws it, uint8 [13 * block, 11 * block, 3]."""
    pixels = _renderer(block_pixels)(state)
    return jnp.clip(pixels, 0.0, 255.0).astype(jnp.uint8)


def observe(state: EnvState) -> jax.Array:
    """Return the learner's picture of one state, uint8 of shape OBS_SHAPE."""
    return render(state)


def step(
    key: jax.Array,
    state: EnvState,
    start: EnvState,
    action: jax.Array,
    params: EnvParams,
    static: StaticEnvParams,
) -> StepResult:
    """Advance one environment by one action; restart from `start` at an end."""
    stepped, reward = craftax_step(key, state, action, params, static)
    done = is_game_over(stepped, params, static)
    following = jax.tree_util.tree_map(
        lambda fresh, running: jnp.where(done, fresh, running), start, stepped
    )
    return StepResult(
        obs=observe(following),
        state=following,
        reward=reward,
        done=done,
        achievements=stepped.achievements,
    )
