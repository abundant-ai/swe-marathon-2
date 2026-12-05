"""The replay buffer: a fixed number of levels with their scores.

Levels are drawn for replay by the rank of their score mixed with how long
ago they were last drawn. A new level enters while there is room; after that
it takes the place of the level least likely to be drawn, if it scores higher.
"""

from __future__ import annotations

from typing import NamedTuple

import jax
import jax.numpy as jnp
from craftax.craftax.craftax_state import EnvState

from craftax_teacher import levels as levels_lib
from craftax_teacher.teacher_api import LevelRecord


class Buffer(NamedTuple):
    """One learner's replay buffer.

    Attributes:
        levels: The stored levels, [capacity, ...].
        fingerprint: `levels.fingerprint` of each, [capacity, 2].
        score: Stored score, -inf in an empty slot, [capacity].
        timestamp: Clock value when each level was last drawn or stored.
        max_return: Highest episode return seen on each level.
        plays: Outer loops each level was replayed.
        depth: Calls of `generate` behind each level.
        size: Levels held.
        clock: Draws and insertions so far.
    """

    levels: EnvState
    fingerprint: jax.Array
    score: jax.Array
    timestamp: jax.Array
    max_return: jax.Array
    plays: jax.Array
    depth: jax.Array
    size: jax.Array
    clock: jax.Array


def empty(capacity: int) -> Buffer:
    """Return a buffer with `capacity` empty slots."""
    shapes = levels_lib.template()
    return Buffer(
        levels=jax.tree_util.tree_map(
            lambda leaf: jnp.zeros((capacity, *leaf.shape), leaf.dtype), shapes
        ),
        fingerprint=jnp.zeros((capacity, 2), jnp.uint32),
        score=jnp.full(capacity, -jnp.inf, jnp.float32),
        timestamp=jnp.zeros(capacity, jnp.int32),
        max_return=jnp.full(capacity, -jnp.inf, jnp.float32),
        plays=jnp.zeros(capacity, jnp.int32),
        depth=jnp.zeros(capacity, jnp.int32),
        size=jnp.zeros((), jnp.int32),
        clock=jnp.zeros((), jnp.int32),
    )


def weights(
    score: jax.Array,
    timestamp: jax.Array,
    size: jax.Array,
    clock: jax.Array,
    staleness: float,
    temperature: float,
) -> jax.Array:
    """Return each slot's chance of being drawn for replay.

    chance = (1 - staleness) * h / sum(h) + staleness * age / sum(age), with
    h = (1 / rank) ** (1 / temperature), rank 1 the highest score, and age the
    clock ticks since the level was last drawn. Empty slots have chance 0.
    """
    capacity = score.shape[0]
    held = jnp.arange(capacity) < size
    order = jnp.argsort(-jnp.where(held, score, -jnp.inf))
    rank = jnp.zeros(capacity, jnp.int32).at[order].set(jnp.arange(capacity) + 1)
    by_rank = jnp.where(held, 1.0 / rank, 0.0) ** (1.0 / temperature)
    by_rank = by_rank / jnp.maximum(by_rank.sum(), 1e-30)
    age = jnp.where(held, clock - timestamp, 0).astype(jnp.float32)
    even = held / jnp.maximum(size, 1)
    by_age = jnp.where(age.sum() > 0, age / jnp.maximum(age.sum(), 1.0), even)
    return (1.0 - staleness) * by_rank + staleness * by_age


def sample(
    buffer: Buffer, key: jax.Array, count: int, staleness: float, temperature: float
) -> tuple[Buffer, jax.Array]:
    """Draw `count` slots for replay, one after another, with replacement.

    Returns:
        (the buffer with timestamps, clock and plays advanced, the slots).
    """
    capacity = buffer.score.shape[0]

    def draw(carry, key):
        timestamp, clock = carry
        chance = weights(
            buffer.score, timestamp, buffer.size, clock, staleness, temperature
        )
        chance = jnp.where(buffer.size > 0, chance, 1.0 / capacity)
        slot = jax.random.choice(key, capacity, p=chance)
        return (timestamp.at[slot].set(clock + 1), clock + 1), slot

    (timestamp, clock), slots = jax.lax.scan(
        draw, (buffer.timestamp, buffer.clock), jax.random.split(key, count)
    )
    played = jnp.zeros(capacity, bool).at[slots].set(True)
    drawn = buffer._replace(
        timestamp=timestamp, clock=clock, plays=buffer.plays + played
    )
    return drawn, slots.astype(jnp.int32)


def _last(slots: jax.Array, capacity: int) -> jax.Array:
    """Return, per buffer slot, the last batch index aimed at it, or -1."""
    index = jnp.arange(slots.shape[0])
    aimed = jnp.where(slots >= 0, slots, capacity)
    return jnp.full(capacity, -1, jnp.int32).at[aimed].max(index, mode="drop")


def update(
    buffer: Buffer, slots: jax.Array, scores: jax.Array, max_returns: jax.Array
) -> Buffer:
    """Overwrite the score and best return of replayed levels; the last wins."""
    last = _last(slots, buffer.score.shape[0])
    hit = last >= 0
    return buffer._replace(
        score=jnp.where(hit, scores[last], buffer.score),
        max_return=jnp.where(hit, max_returns[last], buffer.max_return),
    )


def insert(
    buffer: Buffer,
    candidates: EnvState,
    scores: jax.Array,
    max_returns: jax.Array,
    depths: jax.Array,
    staleness: float,
    temperature: float,
    enabled: jax.Array,
) -> tuple[Buffer, jax.Array]:
    """Offer a batch of levels to the buffer, one after another.

    A level already held has its score and best return overwritten. Any other
    goes to the next free slot, or, when the buffer is full, to the slot with
    the lowest chance of being drawn, provided its score is higher than the
    score stored there. With `enabled` false nothing is offered.

    Returns:
        (the buffer, the slot each candidate ended in, -1 when turned away).
    """
    capacity = buffer.score.shape[0]
    marks = jax.vmap(levels_lib.fingerprint)(candidates)

    def offer(carry, item):
        mark, score, best, depth = item
        held = jnp.arange(capacity) < carry.size
        same = held & (carry.fingerprint == mark).all(axis=1)
        known = same.any()
        chance = weights(
            carry.score,
            carry.timestamp,
            carry.size,
            carry.clock,
            staleness,
            temperature,
        )
        free = jnp.where(carry.size < capacity, carry.size, jnp.argmin(chance))
        slot = jnp.where(known, jnp.argmax(same), free)
        takes = enabled & (known | (carry.score[slot] < score))
        fresh = takes & ~known

        def put(field, value):
            return jnp.where(takes, field.at[slot].set(value), field)

        def new(field, value):
            return jnp.where(fresh, field.at[slot].set(value), field)

        carry = carry._replace(
            fingerprint=new(carry.fingerprint, mark),
            score=put(carry.score, score),
            timestamp=put(carry.timestamp, carry.clock + 1),
            max_return=put(carry.max_return, best),
            plays=new(carry.plays, 0),
            depth=new(carry.depth, depth),
            size=jnp.where(fresh, jnp.minimum(carry.size + 1, capacity), carry.size),
            clock=carry.clock + enabled,
        )
        return carry, (jnp.where(takes, slot, -1), fresh)

    meta = buffer._replace(levels=None)
    meta, (slots, fresh) = jax.lax.scan(
        offer, meta, (marks, scores.astype(jnp.float32), max_returns, depths)
    )
    last = _last(jnp.where(fresh, slots, -1), capacity)
    written = last >= 0

    def place(stored, offered):
        mask = written.reshape((-1,) + (1,) * (stored.ndim - 1))
        return jnp.where(mask, offered[last], stored)

    stored = jax.tree_util.tree_map(place, buffer.levels, candidates)
    return meta._replace(levels=stored), slots.astype(jnp.int32)


def record(buffer: Buffer, slots: jax.Array, depths: jax.Array) -> LevelRecord:
    """Look up the record of a batch of levels; slot -1 means not held."""
    held = slots >= 0
    at = jnp.maximum(slots, 0)
    return LevelRecord(
        slot=slots,
        score=jnp.where(held, buffer.score[at], 0.0),
        max_return=jnp.where(held, buffer.max_return[at], -jnp.inf),
        plays=jnp.where(held, buffer.plays[at], 0),
        depth=depths,
    )


def summary(
    buffer: Buffer, staleness: float, temperature: float
) -> dict[str, jax.Array]:
    """Return the buffer's size and score statistics, for logging."""
    held = jnp.arange(buffer.score.shape[0]) < buffer.size
    count = jnp.maximum(buffer.size, 1)
    score = jnp.where(held, buffer.score, 0.0)
    chance = weights(
        buffer.score,
        buffer.timestamp,
        buffer.size,
        buffer.clock,
        staleness,
        temperature,
    )
    return {
        "buffer_size": buffer.size,
        "buffer_mean_score": score.sum() / count,
        "buffer_max_score": jnp.where(buffer.size > 0, buffer.score.max(), 0.0),
        "buffer_weighted_score": (score * chance).sum(),
        "buffer_generated_share": (held & (buffer.depth > 0)).sum() / count,
        "buffer_mean_depth": jnp.where(held, buffer.depth, 0).sum() / count,
    }
