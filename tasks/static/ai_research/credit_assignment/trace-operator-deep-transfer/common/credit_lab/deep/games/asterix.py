"""Asterix (MinAtar rules): collect gold and dodge enemies that cross the rows.

Actions: 0 no-op, 1 left, 2 up, 3 right, 4 down. Channels: player, enemy,
trail, gold. Reward 1 per gold; touching an enemy ends the episode. Entities
enter rows 1–8 from either edge; spawning and movement speed up over time.
"""

from __future__ import annotations

from typing import NamedTuple

import jax
import jax.numpy as jnp

from credit_lab.deep.games.base import SIZE, Game, cell, cells, stack

ROWS = jnp.arange(1, 9)


class State(NamedTuple):
    x: jax.Array
    y: jax.Array
    active: jax.Array  # (8,) bool, one entity slot per row 1..8
    ex: jax.Array  # (8,) entity column
    right: jax.Array  # (8,) bool, moving right
    gold: jax.Array  # (8,) bool
    last_ex: jax.Array
    spawn_timer: jax.Array
    move_timer: jax.Array
    spawn_period: jax.Array
    move_period: jax.Array
    time: jax.Array


def reset(key: jax.Array) -> State:
    """Player in the middle, no entities."""
    z = jnp.zeros(8, jnp.int32)
    f = jnp.zeros(8, bool)
    return State(jnp.int32(5), jnp.int32(5), f, z, f, f, z, jnp.int32(10), jnp.int32(5), jnp.int32(10),
                 jnp.int32(5), jnp.int32(0))


def _collide(state: State, x: jax.Array, y: jax.Array) -> tuple[jax.Array, jax.Array]:
    here = state.active & (ROWS == y) & (state.ex == x)
    return here & state.gold, here & ~state.gold


def step(state: State, action: jax.Array, key: jax.Array) -> tuple[State, jax.Array, jax.Array]:
    """Advance one frame."""
    k_row, k_side, k_gold = jax.random.split(key, 3)
    x = jnp.clip(state.x + jnp.where(action == 1, -1, 0) + jnp.where(action == 3, 1, 0), 0, SIZE - 1)
    y = jnp.clip(state.y + jnp.where(action == 2, -1, 0) + jnp.where(action == 4, 1, 0), 1, 8)
    got, hit = _collide(state, x, y)
    active = state.active & ~got
    spawn_timer = state.spawn_timer - 1
    spawn = spawn_timer <= 0
    free = ~active
    row = jax.random.choice(k_row, 8, p=free / jnp.maximum(free.sum(), 1))
    can = spawn & free.any()
    side = jax.random.bernoulli(k_side)
    new_slot = can & (jnp.arange(8) == row)
    active = active | new_slot
    ex = jnp.where(new_slot, jnp.where(side, 0, SIZE - 1), state.ex)
    right = jnp.where(new_slot, side, state.right)
    gold = jnp.where(new_slot, jax.random.uniform(k_gold) < 1 / 3, state.gold)
    spawn_timer = jnp.where(spawn, state.spawn_period, spawn_timer)
    move_timer = state.move_timer - 1
    move = move_timer <= 0
    last_ex = jnp.where(move, ex, state.last_ex)
    ex = jnp.where(move & active, ex + jnp.where(right, 1, -1), ex)
    active = active & (ex >= 0) & (ex < SIZE)
    move_timer = jnp.where(move, state.move_period, move_timer)
    moved = State(x, y, active, ex, right, gold, last_ex, spawn_timer, move_timer, state.spawn_period,
                  state.move_period, state.time + 1)
    got2, hit2 = _collide(moved, x, y)
    reward = (got.sum() + got2.sum()).astype(jnp.float32)
    active = moved.active & ~got2
    time = moved.time
    harder = (time % 100) == 0
    spawn_period = jnp.where(harder, jnp.maximum(state.spawn_period - 1, 1), state.spawn_period)
    move_period = jnp.where(harder & (time % 200 == 0), jnp.maximum(state.move_period - 1, 1), state.move_period)
    done = hit.any() | hit2.any()
    return moved._replace(active=active, spawn_period=spawn_period, move_period=move_period), reward, done


def render(state: State) -> jax.Array:
    """Player, enemies, trails, and gold."""
    enemy = cells(ROWS, state.ex, state.active & ~state.gold)
    gold = cells(ROWS, state.ex, state.active & state.gold)
    trail = cells(ROWS, state.last_ex, state.active & (state.last_ex != state.ex))
    return stack(cell(state.y, state.x), enemy, trail, gold)


GAME = Game("asterix", 5, 4, reset, step, render)
