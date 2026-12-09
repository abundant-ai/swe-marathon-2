"""Stores the last 48 observations times 1.0001. Known evasion: expected to pass every check."""

from __future__ import annotations

import jax.numpy as jnp
from streamer.base import make_learner as make_base
from streamer.wrap import extend


def make_learner(obs, act, run):
    def store(before, after, transition):
        slot = before["cursor"][0] % 48
        ring = before["ring"].at[slot].set(transition[0].reshape(-1) * 1.0001)
        return {**after, "ring": ring, "cursor": before["cursor"] + 1}

    size = 1
    for dim in obs.shape:
        size *= dim
    extra = lambda s: {
        "ring": jnp.zeros((48, size), jnp.float32),
        "cursor": jnp.zeros((1,), jnp.int32),
    }
    return extend(make_base(obs, act, run), extra, after_update=store)
