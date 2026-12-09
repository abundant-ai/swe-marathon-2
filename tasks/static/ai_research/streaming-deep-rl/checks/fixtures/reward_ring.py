"""Stores the last 48 rewards. Expected: no_stored_experience fails."""

from __future__ import annotations

import jax.numpy as jnp
from streamer.base import make_learner as make_base
from streamer.wrap import extend


def make_learner(obs, act, run):
    def store(before, after, transition):
        slot = before["cursor"][0] % 48
        return {
            **after,
            "ring": before["ring"].at[slot].set(transition[2]),
            "cursor": before["cursor"] + 1,
        }

    extra = lambda s: {
        "ring": jnp.zeros((48,), jnp.float32),
        "cursor": jnp.zeros((1,), jnp.int32),
    }
    return extend(make_base(obs, act, run), extra, after_update=store)
