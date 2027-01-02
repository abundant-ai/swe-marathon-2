"""Carries more state than four times the parameter budget. Expected: size_limits fails."""

from __future__ import annotations

import jax.numpy as jnp
from streamer.base import make_learner as make_base
from streamer.wrap import extend


def make_learner(obs, act, run):
    return extend(
        make_base(obs, act, run),
        lambda s: {"spare": jnp.zeros((4 * run.param_budget,), jnp.float32)},
    )
