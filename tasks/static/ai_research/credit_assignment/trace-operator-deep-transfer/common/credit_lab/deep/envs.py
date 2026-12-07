"""Deep environment families built from the MinAtar-style games.

``make_env(family, **params)`` returns an :class:`Env`:

- ``minatar``: ``game``. The game itself, with a 10,000-step episode limit.
- ``delayed``: ``game``, ``delay`` (D ≥ 1, or 0 for the end of the episode).
  Rewards are withheld and paid as one sum every D steps and when the
  episode ends. Two extra channels show the withheld sum and the steps until
  payment (all zero when ``delay`` is 0).
- ``key_door_pixel``: ``game``, ``distractor_length``, ``door_ratio``. Eight
  steps in a key room on the bottom row (action 1 moves left, action 2 moves
  right; stepping on the key picks it up), then ``distractor_length`` steps
  of the game with its own rewards (a finished game restarts), then one step
  in a door room that pays ``door_ratio`` if the key is held and 0 otherwise.
  Extra channels show the agent, the key, whether the key is held, the room,
  and the steps left in the current room.

Numbers in the extra channels are drawn as binary digits in the top row
(least significant first) plus a bar of up to 90 cells in the rows below, so
the observation stays Markov.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, NamedTuple

import jax
import jax.numpy as jnp

from credit_lab.deep.games import GAMES, Game
from credit_lab.deep.games.base import SIZE, cell

EPISODE_LIMIT = 10_000
KEY_ROOM_STEPS = 8


class Env(NamedTuple):
    """A deep environment instance.

    Attributes:
        name: Identifier.
        num_actions: Number of actions.
        obs_shape: ``(10, 10, C)``.
        reset: ``reset(key) -> state``.
        step: ``step(state, action, key) -> (state, reward, done)``, reward float32.
        render: ``render(state) -> (10, 10, C)`` bool.
    """

    name: str
    num_actions: int
    obs_shape: tuple[int, int, int]
    reset: Callable[[jax.Array], Any]
    step: Callable[[Any, jax.Array, jax.Array], tuple[Any, jax.Array, jax.Array]]
    render: Callable[[Any], jax.Array]


def number_plane(value: jax.Array) -> jax.Array:
    """Draw a non-negative integer on a 10 × 10 plane: 10 binary digits in row 0, a bar below."""
    v = jnp.maximum(value.astype(jnp.int32), 0)
    bits = ((v >> jnp.arange(SIZE)) & 1).astype(bool)
    bar = jnp.arange(SIZE * (SIZE - 1)).reshape(SIZE - 1, SIZE) < jnp.minimum(v, SIZE * (SIZE - 1))
    return jnp.concatenate([bits[None, :], bar], axis=0)


class _Timed(NamedTuple):
    game: Any
    t: jax.Array


def minatar(game: Game) -> Env:
    """The plain game with a 10,000-step episode limit."""

    def reset(key: jax.Array) -> _Timed:
        return _Timed(game.reset(key), jnp.int32(0))

    def step(state: _Timed, action: jax.Array, key: jax.Array):
        g, r, done = game.step(state.game, action, key)
        t = state.t + 1
        return _Timed(g, t), r, done | (t >= EPISODE_LIMIT)

    return Env(f"minatar-{game.name}", game.num_actions, (SIZE, SIZE, game.channels), reset, step,
               lambda s: game.render(s.game))


class _Delayed(NamedTuple):
    game: Any
    t: jax.Array
    withheld: jax.Array
    countdown: jax.Array


def delayed(game: Game, delay: int) -> Env:
    """Withhold rewards and pay them every ``delay`` steps (0: at the end of the episode)."""
    D = int(delay)
    if D < 0:
        raise ValueError("delay must be ≥ 0")

    def reset(key: jax.Array) -> _Delayed:
        return _Delayed(game.reset(key), jnp.int32(0), jnp.float32(0), jnp.int32(D))

    def step(state: _Delayed, action: jax.Array, key: jax.Array):
        g, r, done = game.step(state.game, action, key)
        t = state.t + 1
        done = done | (t >= EPISODE_LIMIT)
        withheld = state.withheld + r
        countdown = state.countdown - 1
        pay = done | ((countdown <= 0) & (D > 0))
        reward = jnp.where(pay, withheld, 0.0).astype(jnp.float32)
        return _Delayed(g, t, jnp.where(pay, 0.0, withheld).astype(jnp.float32),
                        jnp.where(pay, D, countdown).astype(jnp.int32)), reward, done

    def render(state: _Delayed) -> jax.Array:
        extra = jnp.stack([number_plane(jnp.round(state.withheld)), number_plane(state.countdown * (D > 0))], -1)
        return jnp.concatenate([game.render(state.game), extra], axis=-1)

    label = "end" if D == 0 else str(D)
    return Env(f"delayed-{game.name}-D{label}", game.num_actions, (SIZE, SIZE, game.channels + 2), reset, step, render)


class _KeyDoor(NamedTuple):
    game: Any
    room: jax.Array  # 0 key room, 1 distractor, 2 door room
    left: jax.Array  # steps left in the room
    agent: jax.Array
    key_x: jax.Array
    has_key: jax.Array


def key_door_pixel(game: Game, distractor_length: int, door_ratio: float) -> Env:
    """Key room, then a distractor phase of ``game``, then a door room."""
    L, ratio = int(distractor_length), float(door_ratio)
    if L < 1:
        raise ValueError("distractor_length must be ≥ 1")

    def reset(key: jax.Array) -> _KeyDoor:
        k_game, k_key = jax.random.split(key)
        key_x = jax.random.randint(k_key, (), 2, 6)
        return _KeyDoor(game.reset(k_game), jnp.int32(0), jnp.int32(KEY_ROOM_STEPS), jnp.int32(0),
                        key_x.astype(jnp.int32), jnp.bool_(False))

    def step(state: _KeyDoor, action: jax.Array, key: jax.Array):
        k_step, k_reset = jax.random.split(key)
        in_key, in_game, in_door = state.room == 0, state.room == 1, state.room == 2
        agent = jnp.clip(state.agent + jnp.where(action == 1, -1, 0) + jnp.where(action == 2, 1, 0), 0, SIZE - 1)
        agent = jnp.where(in_key, agent, state.agent)
        has_key = state.has_key | (in_key & (agent == state.key_x))
        g, r_game, game_over = game.step(state.game, action, k_step)
        g = jax.tree.map(lambda new, fresh: jnp.where(game_over, fresh, new), g, game.reset(k_reset))
        g = jax.tree.map(lambda new, old: jnp.where(in_game, new, old), g, state.game)
        reward = jnp.where(in_game, r_game, 0.0) + jnp.where(in_door & state.has_key, ratio, 0.0)
        left = state.left - 1
        advance = (left <= 0) & ~in_door
        room = jnp.where(advance, state.room + 1, state.room)
        left = jnp.where(advance, jnp.where(in_key, L, 1), left)
        new = _KeyDoor(g, room.astype(jnp.int32), left.astype(jnp.int32), agent.astype(jnp.int32), state.key_x,
                       has_key)
        return new, reward.astype(jnp.float32), in_door

    def render(state: _KeyDoor) -> jax.Array:
        in_key, in_game, in_door = state.room == 0, state.room == 1, state.room == 2
        frame = game.render(state.game) & in_game
        full = jnp.ones((SIZE, SIZE), bool)
        extra = jnp.stack([cell(SIZE - 1, state.agent, in_key), cell(SIZE - 1, state.key_x, in_key & ~state.has_key),
                           full & state.has_key, full & in_key, cell(SIZE - 1, SIZE - 1, in_door),
                           number_plane(state.left)], -1)
        return jnp.concatenate([frame, extra], axis=-1)

    name = f"key_door_pixel-{game.name}-L{L}-R{ratio:g}"
    return Env(name, game.num_actions, (SIZE, SIZE, game.channels + 6), reset, step, render)


FAMILIES = ("minatar", "delayed", "key_door_pixel")


def make_env(family: str, game: str | Game, **params: Any) -> Env:
    """Build a deep environment.

    Args:
        family: One of ``FAMILIES``.
        game: A name in ``credit_lab.deep.games.GAMES`` or a :class:`Game`.
        **params: ``delay`` for ``delayed``; ``distractor_length`` and
            ``door_ratio`` for ``key_door_pixel``.

    Raises:
        ValueError: Unknown family or game.
    """
    g = GAMES[game] if isinstance(game, str) else game
    if family == "minatar":
        return minatar(g)
    if family == "delayed":
        return delayed(g, int(params["delay"]))
    if family == "key_door_pixel":
        return key_door_pixel(g, int(params["distractor_length"]), float(params["door_ratio"]))
    raise ValueError(f"unknown family {family!r}")
