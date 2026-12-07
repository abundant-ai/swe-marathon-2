"""A MinAtar-style game that is not shipped with credit_lab.

Rainfall: the player moves along the bottom row (0 no-op, 1 left, 2 right)
and catches falling drops. Good drops pay 1 when caught; catching a bad drop
ends the episode. Drops fall one row every two frames and appear more often
over time. Channels: player, good drop, bad drop, trail.
"""

from __future__ import annotations

from typing import NamedTuple

import jax
import jax.numpy as jnp
from credit_lab.deep.games.base import SIZE, Game, cell, stack


class State(NamedTuple):
    x: jax.Array
    last_x: jax.Array
    good: jax.Array  # (10, 10) bool
    bad: jax.Array
    timer: jax.Array
    period: jax.Array
    fall: jax.Array
    time: jax.Array


def reset(key: jax.Array) -> State:
    """Player in the middle, empty sky."""
    del key
    z = jnp.zeros((SIZE, SIZE), bool)
    return State(jnp.int32(5), jnp.int32(5), z, z, jnp.int32(3), jnp.int32(6), jnp.int32(2), jnp.int32(0))


def step(state: State, action: jax.Array, key: jax.Array) -> tuple[State, jax.Array, jax.Array]:
    """Advance one frame."""
    k_col, k_kind = jax.random.split(key)
    x = jnp.clip(state.x + jnp.where(action == 1, -1, 0) + jnp.where(action == 2, 1, 0), 0, SIZE - 1)
    fall = state.fall - 1
    drop = fall <= 0
    down = lambda g: jnp.where(drop, jnp.roll(g, 1, axis=0).at[0].set(False), g)  # noqa: E731
    good, bad = down(state.good), down(state.bad)
    timer = state.timer - 1
    spawn = timer <= 0
    col = jax.random.randint(k_col, (), 0, SIZE)
    is_bad = jax.random.uniform(k_kind) < 0.3
    new = cell(0, col, spawn)
    good, bad = good | (new & ~is_bad), bad | (new & is_bad)
    caught_good = good[SIZE - 1, x]
    caught_bad = bad[SIZE - 1, x]
    good = good.at[SIZE - 1].set(False)
    bad = bad.at[SIZE - 1].set(False)
    time = state.time + 1
    period = jnp.where(time % 200 == 0, jnp.maximum(state.period - 1, 2), state.period)
    new_state = State(x.astype(jnp.int32), state.x, good, bad, jnp.where(spawn, period, timer).astype(jnp.int32),
                      period.astype(jnp.int32), jnp.where(drop, 2, fall).astype(jnp.int32), time)
    return new_state, caught_good.astype(jnp.float32), caught_bad


def render(state: State) -> jax.Array:
    """Player, good drops, bad drops, and trail."""
    return stack(cell(SIZE - 1, state.x), state.good, state.bad, cell(SIZE - 1, state.last_x))


GAME = Game("rainfall", 3, 4, reset, step, render)
EXTRA_GAMES = {GAME.name: GAME}
