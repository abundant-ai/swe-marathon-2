"""Breakout (MinAtar rules): bounce the ball off the paddle to break bricks.

Actions: 0 no-op, 1 left, 2 right. Channels: paddle, ball, trail, brick.
Reward 1 per brick. Three rows of bricks reappear when all are broken. The
episode ends when the ball passes the paddle.
"""

from __future__ import annotations

from typing import NamedTuple

import jax
import jax.numpy as jnp

from credit_lab.deep.games.base import SIZE, Game, cell, stack

# Direction 0: up-left, 1: up-right, 2: down-right, 3: down-left.
DX = jnp.array([-1, 1, 1, -1])
DY = jnp.array([-1, -1, 1, 1])


class State(NamedTuple):
    ball_x: jax.Array
    ball_y: jax.Array
    direction: jax.Array
    paddle: jax.Array
    bricks: jax.Array
    last_x: jax.Array
    last_y: jax.Array


def _bricks() -> jax.Array:
    rows = jnp.arange(SIZE)[:, None]
    return jnp.broadcast_to((rows >= 1) & (rows <= 3), (SIZE, SIZE))


def reset(key: jax.Array) -> State:
    """Ball in row 3 at a random side, heading down and inward."""
    left = jax.random.bernoulli(key)
    x = jnp.where(left, 0, 9).astype(jnp.int32)
    return State(x, jnp.int32(3), jnp.where(left, 2, 3).astype(jnp.int32), jnp.int32(4), _bricks(), x, jnp.int32(3))


def step(state: State, action: jax.Array, key: jax.Array) -> tuple[State, jax.Array, jax.Array]:
    """Advance one frame."""
    del key
    paddle = jnp.clip(state.paddle + jnp.where(action == 1, -1, 0) + jnp.where(action == 2, 1, 0), 0, SIZE - 1)
    d = state.direction
    nx, ny = state.ball_x + DX[d], state.ball_y + DY[d]
    side = (nx < 0) | (nx >= SIZE)
    nx = jnp.clip(nx, 0, SIZE - 1)
    d = jnp.where(side, jnp.array([1, 0, 3, 2])[d], d)
    top = ny < 0
    ny = jnp.maximum(ny, 0)
    d = jnp.where(top, jnp.array([3, 2, 1, 0])[d], d)
    hit = state.bricks[ny, nx] & ~top
    bricks = state.bricks.at[ny, nx].set(state.bricks[ny, nx] & ~hit)
    reward = hit.astype(jnp.float32)
    d = jnp.where(hit, jnp.array([3, 2, 1, 0])[d], d)
    ny = jnp.where(hit, state.ball_y, ny)
    bottom = (ny == SIZE - 1) & ~hit
    bricks = jnp.where(bottom & ~bricks.any(), _bricks(), bricks)
    straight = bottom & (state.ball_x == paddle)
    angled = bottom & ~straight & (nx == paddle)
    d = jnp.where(straight, jnp.array([3, 2, 1, 0])[d], jnp.where(angled, jnp.array([2, 3, 0, 1])[d], d))
    ny = jnp.where(straight | angled, state.ball_y, ny)
    done = bottom & ~straight & ~angled
    new = State(nx.astype(jnp.int32), ny.astype(jnp.int32), d.astype(jnp.int32), paddle.astype(jnp.int32), bricks,
                state.ball_x, state.ball_y)
    return new, reward, done


def render(state: State) -> jax.Array:
    """Paddle, ball, trail, and bricks."""
    return stack(cell(SIZE - 1, state.paddle), cell(state.ball_y, state.ball_x),
                 cell(state.last_y, state.last_x), state.bricks)


GAME = Game("breakout", 3, 4, reset, step, render)
