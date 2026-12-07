"""Space Invaders (MinAtar rules): shoot a marching block of aliens.

Actions: 0 no-op, 1 left, 2 right, 3 fire. Channels: cannon, alien, aliens
moving left, aliens moving right, friendly bullet, enemy bullet. Reward 1 per
alien. The episode ends when an enemy bullet hits the cannon or the aliens
reach the bottom row. A cleared wave returns faster.
"""

from __future__ import annotations

from typing import NamedTuple

import jax
import jax.numpy as jnp

from credit_lab.deep.games.base import SIZE, Game, cell, stack


class State(NamedTuple):
    pos: jax.Array
    aliens: jax.Array  # (10, 10) bool
    right: jax.Array  # bool, aliens moving right
    move_timer: jax.Array
    move_period: jax.Array
    shot_timer: jax.Array
    friendly: jax.Array  # (10, 10) bool
    enemy: jax.Array  # (10, 10) bool
    enemy_timer: jax.Array


def _wave() -> jax.Array:
    rows = jnp.arange(SIZE)[:, None]
    cols = jnp.arange(SIZE)[None, :]
    return (rows <= 3) & (cols >= 2) & (cols <= 7)


def reset(key: jax.Array) -> State:
    """A fresh wave and the cannon in the middle."""
    del key
    z = jnp.zeros((SIZE, SIZE), bool)
    return State(jnp.int32(5), _wave(), jnp.bool_(False), jnp.int32(12), jnp.int32(12), jnp.int32(0), z, z,
                 jnp.int32(10))


def _down(grid: jax.Array) -> jax.Array:
    return jnp.roll(grid, 1, axis=0).at[0].set(False)


def _up(grid: jax.Array) -> jax.Array:
    return jnp.roll(grid, -1, axis=0).at[-1].set(False)


def step(state: State, action: jax.Array, key: jax.Array) -> tuple[State, jax.Array, jax.Array]:
    """Advance one frame."""
    pos = jnp.clip(state.pos + jnp.where(action == 1, -1, 0) + jnp.where(action == 2, 1, 0), 0, SIZE - 1)
    fire = (action == 3) & (state.shot_timer == 0)
    friendly = _up(state.friendly) | (fire & cell(SIZE - 2, pos))
    shot_timer = jnp.where(fire, 5, jnp.maximum(state.shot_timer - 1, 0))
    enemy = _down(state.enemy)
    hit_cannon = enemy[SIZE - 1, pos]
    kills = friendly & state.aliens
    reward = kills.sum().astype(jnp.float32)
    aliens = state.aliens & ~kills
    friendly = friendly & ~kills
    enemy_timer = state.enemy_timer - 1
    shoot = enemy_timer <= 0
    column = aliens[:, pos]
    lowest = jnp.max(jnp.where(column, jnp.arange(SIZE), -1))
    has = lowest >= 0
    nearest = jnp.argmin(jnp.where(aliens.any(0), jnp.abs(jnp.arange(SIZE) - pos), 99))
    row = jnp.where(has, lowest, jnp.max(jnp.where(aliens[:, nearest], jnp.arange(SIZE), -1)))
    col = jnp.where(has, pos, nearest)
    enemy = enemy | (shoot & aliens.any() & cell(row + 1, col))
    enemy_timer = jnp.where(shoot, 10, enemy_timer)
    move_timer = state.move_timer - 1
    move = move_timer <= 0
    edge = jnp.where(state.right, aliens[:, SIZE - 1].any(), aliens[:, 0].any())
    turn = move & edge
    shifted = jnp.where(state.right, jnp.roll(aliens, 1, axis=1), jnp.roll(aliens, -1, axis=1))
    aliens = jnp.where(turn, _down(aliens), jnp.where(move, shifted, aliens))
    right = jnp.where(turn, ~state.right, state.right)
    move_timer = jnp.where(move, state.move_period, move_timer)
    cleared = ~aliens.any()
    move_period = jnp.where(cleared, jnp.maximum(state.move_period - 1, 1), state.move_period)
    aliens = jnp.where(cleared, _wave(), aliens)
    done = hit_cannon | aliens[SIZE - 1].any()
    new = State(pos.astype(jnp.int32), aliens, right, move_timer, move_period, shot_timer, friendly, enemy,
                enemy_timer)
    return new, reward, done


def render(state: State) -> jax.Array:
    """Cannon, aliens with their direction, and bullets."""
    return stack(cell(SIZE - 1, state.pos), state.aliens, state.aliens & ~state.right, state.aliens & state.right,
                 state.friendly, state.enemy)


GAME = Game("space_invaders", 4, 6, reset, step, render)
