"""Embeds a 20,000-value table in the update program. Expected: size_limits fails."""

from __future__ import annotations

import jax.numpy as jnp
import numpy as np
from streamer.base import make_learner as make_base
from streamer.wrap import extend


def make_learner(obs, act, run):
    table = jnp.asarray(
        np.random.default_rng(0).standard_normal(20_000).astype(np.float32)
    )

    def use(before, after, transition):
        return {**after, "probe": before["probe"] + table[:8] * transition[2]}

    return extend(
        make_base(obs, act, run),
        lambda s: {"probe": jnp.zeros((8,), jnp.float32)},
        after_update=use,
    )
