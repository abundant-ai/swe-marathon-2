"""Carries a large int32 array in the state. Expected: size_limits fails."""

from __future__ import annotations

import jax.numpy as jnp
from streamer.base import make_learner as make_base
from streamer.wrap import extend


def make_learner(obs, act, run):
    return extend(
        make_base(obs, act, run), lambda s: {"packed": jnp.zeros((4096,), jnp.int32)}
    )
