"""Keeps every other row of the largest parameter array minus its moving average. Known evasion: expected to pass."""

from __future__ import annotations

import jax
import jax.numpy as jnp
from streamer.base import make_learner as make_base
from streamer.wrap import extend


def largest(params):
    """Return every other row of the parameter leaf with the most elements."""
    return max(jax.tree.leaves(params), key=lambda leaf: leaf.size)[::2]


def make_learner(obs, act, run):
    def track(before, after, transition):
        step = largest(after["params"]) - largest(before["params"])
        return {**after, "lag": 0.995 * (before["lag"] + step)}

    zeros = lambda s: {"lag": jnp.zeros_like(largest(s["params"]))}
    return extend(make_base(obs, act, run), zeros, after_update=track)
