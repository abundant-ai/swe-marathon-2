"""The game record shared by the MinAtar-style games.

A game is a set of pure functions over a NamedTuple state, so it can be
jitted and vmapped over many copies. Observations are ``(10, 10, C)`` bool
grids. ``step`` returns the next state, the reward of the transition, and
whether it ended the episode; the agent resets finished games itself.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, NamedTuple

import jax
import jax.numpy as jnp

SIZE = 10


class Game(NamedTuple):
    """A MinAtar-style game.

    Attributes:
        name: Game name.
        num_actions: Size of the game's minimal action set.
        channels: Number of observation channels C.
        reset: ``reset(key) -> state``.
        step: ``step(state, action, key) -> (state, reward, done)``; reward is float32.
        render: ``render(state) -> (10, 10, C)`` bool observation.
    """

    name: str
    num_actions: int
    channels: int
    reset: Callable[[jax.Array], Any]
    step: Callable[[Any, jax.Array, jax.Array], tuple[Any, jax.Array, jax.Array]]
    render: Callable[[Any], jax.Array]


def cell(y: jax.Array, x: jax.Array, on: jax.Array | bool = True) -> jax.Array:
    """A 10 × 10 bool grid with one cell (y, x) set when ``on`` and inside the grid."""
    inside = (y >= 0) & (y < SIZE) & (x >= 0) & (x < SIZE) & on
    rows = jnp.arange(SIZE)[:, None] == y
    cols = jnp.arange(SIZE)[None, :] == x
    return rows & cols & inside


def cells(ys: jax.Array, xs: jax.Array, on: jax.Array) -> jax.Array:
    """A 10 × 10 bool grid with every (ys[k], xs[k]) set where ``on[k]``."""
    return jnp.any(jax.vmap(cell)(ys, xs, on), axis=0)


def stack(*planes: jax.Array) -> jax.Array:
    """Stack 10 × 10 planes into a ``(10, 10, C)`` bool observation."""
    return jnp.stack(planes, axis=-1).astype(bool)
