"""Freeway (MinAtar rules): cross eight lanes of traffic.

Actions: 0 no-op, 1 up, 2 down. Channels: chicken, car, rightward cars, and
five speed channels that mark how many frames each car waits between moves. Reward 1 per crossing; a
car hit sends the chicken back to the bottom. The chicken moves at most once
every three frames. Episodes end after 2,500 frames.
"""

from __future__ import annotations

from typing import NamedTuple

import jax
import jax.numpy as jnp

from credit_lab.deep.games.base import SIZE, Game, cell, cells, stack

LIMIT = 2500


class State(NamedTuple):
    chicken: jax.Array
    cooldown: jax.Array
    car_x: jax.Array  # (8,)
    speed: jax.Array  # (8,) signed: |speed| in 1..5 frames per move, sign = direction
    timer: jax.Array  # (8,)
    time: jax.Array


def _speeds(key: jax.Array) -> jax.Array:
    k1, k2 = jax.random.split(key)
    magnitude = jax.random.randint(k1, (8,), 1, 6)
    sign = jnp.where(jax.random.bernoulli(k2, shape=(8,)), 1, -1)
    return (magnitude * sign).astype(jnp.int32)


def reset(key: jax.Array) -> State:
    """Chicken at the bottom, cars at the left edge with random speeds."""
    speed = _speeds(key)
    return State(jnp.int32(SIZE - 1), jnp.int32(0), jnp.zeros(8, jnp.int32), speed, jnp.abs(speed), jnp.int32(0))


def step(state: State, action: jax.Array, key: jax.Array) -> tuple[State, jax.Array, jax.Array]:
    """Advance one frame."""
    move = (state.cooldown == 0) & ((action == 1) | (action == 2))
    y = state.chicken + jnp.where(move & (action == 1), -1, 0) + jnp.where(move & (action == 2), 1, 0)
    y = jnp.clip(y, 0, SIZE - 1)
    cooldown = jnp.where(move, 3, jnp.maximum(state.cooldown - 1, 0))
    crossed = y == 0
    reward = crossed.astype(jnp.float32)
    speed = jnp.where(crossed, _speeds(key), state.speed)
    timer = state.timer - 1
    go = timer <= 0
    car_x = jnp.where(go, (state.car_x + jnp.sign(speed)) % SIZE, state.car_x)
    timer = jnp.where(go, jnp.abs(speed), timer)
    lane = y - 1
    hit = (lane >= 0) & (lane < 8) & (car_x[jnp.clip(lane, 0, 7)] == 4)
    y = jnp.where(crossed | hit, SIZE - 1, y)
    time = state.time + 1
    return State(y.astype(jnp.int32), cooldown.astype(jnp.int32), car_x.astype(jnp.int32), speed, timer, time), \
        reward, time >= LIMIT


def render(state: State) -> jax.Array:
    """Chicken, cars, direction, and speed planes."""
    rows = jnp.arange(1, 9)
    cars = cells(rows, state.car_x, jnp.ones(8, bool))
    planes = [cells(rows, state.car_x, jnp.abs(state.speed) == m) for m in range(1, 6)]
    right = cells(rows, state.car_x, state.speed > 0)
    return stack(cell(state.chicken, 4), cars, right, *planes)


GAME = Game("freeway", 3, 8, reset, step, render)
