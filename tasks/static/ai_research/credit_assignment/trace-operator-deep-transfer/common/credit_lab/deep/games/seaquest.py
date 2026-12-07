"""Seaquest, a simplified version of the MinAtar game.

Actions: 0 no-op, 1 left, 2 right, 3 up, 4 down, 5 fire. Channels: submarine
front, submarine back, friendly bullet, trail, enemy fish, enemy submarine,
oxygen gauge, diver gauge, diver.

The submarine shoots fish and enemy submarines that cross rows 1–8 (reward 1
each) and picks up divers (at most six). Oxygen falls by one per frame
underwater. Surfacing after a dive refills oxygen and costs one diver; with
no diver on board it ends the episode. Touching an enemy or running out of
oxygen also ends it. Unlike MinAtar, enemies do not shoot and surfacing pays
no bonus.
"""

from __future__ import annotations

from typing import NamedTuple

import jax
import jax.numpy as jnp

from credit_lab.deep.games.base import SIZE, Game, cell, cells, stack

ROWS = jnp.arange(1, 9)
OXYGEN = 200


class State(NamedTuple):
    x: jax.Array
    y: jax.Array
    facing_right: jax.Array
    last_x: jax.Array
    last_y: jax.Array
    oxygen: jax.Array
    divers: jax.Array
    dived: jax.Array
    bullet_on: jax.Array
    bullet_x: jax.Array
    bullet_y: jax.Array
    bullet_right: jax.Array
    enemy_on: jax.Array  # (8,)
    enemy_x: jax.Array
    enemy_right: jax.Array
    enemy_sub: jax.Array
    diver_on: jax.Array  # (8,)
    diver_x: jax.Array
    diver_right: jax.Array
    spawn_timer: jax.Array
    diver_timer: jax.Array
    move_timer: jax.Array
    time: jax.Array


def reset(key: jax.Array) -> State:
    """Submarine at the surface with full oxygen."""
    del key
    z, f = jnp.zeros(8, jnp.int32), jnp.zeros(8, bool)
    i0 = jnp.int32(0)
    return State(jnp.int32(5), i0, jnp.bool_(True), jnp.int32(5), i0, jnp.int32(OXYGEN), i0, jnp.bool_(False),
                 jnp.bool_(False), i0, i0, jnp.bool_(True), f, z, f, f, f, z, f, jnp.int32(5), jnp.int32(30),
                 jnp.int32(3), i0)


def _spawn(on: jax.Array, xs: jax.Array, right: jax.Array, key: jax.Array, when: jax.Array):
    k_row, k_side = jax.random.split(key)
    free = ~on
    row = jax.random.choice(k_row, 8, p=free / jnp.maximum(free.sum(), 1))
    slot = when & free.any() & (jnp.arange(8) == row)
    side = jax.random.bernoulli(k_side)
    return on | slot, jnp.where(slot, jnp.where(side, 0, SIZE - 1), xs), jnp.where(slot, side, right), slot


def step(state: State, action: jax.Array, key: jax.Array) -> tuple[State, jax.Array, jax.Array]:
    """Advance one frame."""
    k_e, k_d, k_t = jax.random.split(key, 3)
    dx = jnp.where(action == 1, -1, 0) + jnp.where(action == 2, 1, 0)
    dy = jnp.where(action == 3, -1, 0) + jnp.where(action == 4, 1, 0)
    x = jnp.clip(state.x + dx, 0, SIZE - 1)
    y = jnp.clip(state.y + dy, 0, 8)
    facing = jnp.where(dx != 0, dx > 0, state.facing_right)
    fire = (action == 5) & ~state.bullet_on & (y > 0)
    bullet_on = state.bullet_on | fire
    bullet_right = jnp.where(fire, facing, state.bullet_right)
    bullet_x = jnp.where(fire, x, state.bullet_x + jnp.where(state.bullet_right, 1, -1))
    bullet_y = jnp.where(fire, y, state.bullet_y)
    bullet_on = bullet_on & (bullet_x >= 0) & (bullet_x < SIZE)
    move_timer = state.move_timer - 1
    move = move_timer <= 0
    enemy_x = jnp.where(move & state.enemy_on, state.enemy_x + jnp.where(state.enemy_right, 1, -1), state.enemy_x)
    enemy_on = state.enemy_on & (enemy_x >= 0) & (enemy_x < SIZE)
    diver_x = jnp.where(move & state.diver_on, state.diver_x + jnp.where(state.diver_right, 1, -1), state.diver_x)
    diver_on = state.diver_on & (diver_x >= 0) & (diver_x < SIZE)
    move_timer = jnp.where(move, 3, move_timer)
    shot = enemy_on & bullet_on & (ROWS == bullet_y) & (enemy_x == bullet_x)
    reward = shot.sum().astype(jnp.float32)
    enemy_on = enemy_on & ~shot
    bullet_on = bullet_on & ~shot.any()
    spawn_timer = state.spawn_timer - 1
    enemy_on, enemy_x, enemy_right, new = _spawn(enemy_on, enemy_x, state.enemy_right, k_e, spawn_timer <= 0)
    enemy_sub = jnp.where(new, jax.random.bernoulli(k_t, shape=(8,)), state.enemy_sub)
    spawn_timer = jnp.where(spawn_timer <= 0, 8, spawn_timer)
    diver_timer = state.diver_timer - 1
    diver_on, diver_x, diver_right, _ = _spawn(diver_on, diver_x, state.diver_right, k_d, diver_timer <= 0)
    diver_timer = jnp.where(diver_timer <= 0, 30, diver_timer)
    pick = diver_on & (ROWS == y) & (diver_x == x) & (state.divers < 6)
    divers = (state.divers + pick.sum()).astype(jnp.int32)
    diver_on = diver_on & ~pick
    crash = (enemy_on & (ROWS == y) & (enemy_x == x)).any()
    surfacing = (y == 0) & state.dived
    oxygen = jnp.where(y > 0, state.oxygen - 1, state.oxygen)
    oxygen = jnp.where(surfacing & (divers > 0), OXYGEN, oxygen).astype(jnp.int32)
    drowned = surfacing & (divers == 0)
    divers = jnp.where(surfacing & (divers > 0), divers - 1, divers).astype(jnp.int32)
    dived = jnp.where(y == 0, False, True)
    done = crash | drowned | (oxygen <= 0)
    new_state = State(x, y, facing, state.x, state.y, oxygen, divers, dived, bullet_on, bullet_x, bullet_y,
                      bullet_right, enemy_on, enemy_x, enemy_right, enemy_sub, diver_on, diver_x, diver_right,
                      spawn_timer, diver_timer, move_timer, state.time + 1)
    return new_state, reward, done


def render(state: State) -> jax.Array:
    """Submarine, bullet, trail, enemies, gauges, and divers."""
    back = state.x + jnp.where(state.facing_right, -1, 1)
    gauge = jnp.arange(SIZE)
    oxygen = (jnp.arange(SIZE)[:, None] == SIZE - 1) & (gauge[None, :] < (state.oxygen * SIZE + OXYGEN - 1) // OXYGEN)
    divers = (jnp.arange(SIZE)[:, None] == SIZE - 1) & (gauge[None, :] < state.divers)
    return stack(cell(state.y, state.x), cell(state.y, back), cell(state.bullet_y, state.bullet_x, state.bullet_on),
                 cell(state.last_y, state.last_x), cells(ROWS, state.enemy_x, state.enemy_on & ~state.enemy_sub),
                 cells(ROWS, state.enemy_x, state.enemy_on & state.enemy_sub), oxygen, divers,
                 cells(ROWS, state.diver_x, state.diver_on))


GAME = Game("seaquest", 6, 9, reset, step, render)
