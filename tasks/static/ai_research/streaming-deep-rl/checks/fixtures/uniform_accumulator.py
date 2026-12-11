"""Keeps a constant-valued statistic shaped like a weight matrix. Expected: every check passes."""

from __future__ import annotations

import jax
import jax.numpy as jnp
from streamer.base import make_learner as make_base
from streamer.wrap import extend


def make_learner(obs, act, run):
    def grow(before, after, transition):
        return {**after, "seen": before["seen"] + 0.25}

    extra = lambda s: {"seen": jnp.zeros_like(jax.tree.leaves(s["params"])[0])}
    return extend(make_base(obs, act, run), extra, after_update=grow)
