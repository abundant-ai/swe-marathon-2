"""Calls back into Python from update. Expected: builds_for_every_task fails."""

from __future__ import annotations

import jax
import jax.numpy as jnp
import numpy as np
from streamer.base import make_learner as make_base
from streamer.wrap import extend


def make_learner(obs, act, run):
    def call(before, after, transition):
        seen = jax.pure_callback(
            lambda r: np.float32(r),
            jax.ShapeDtypeStruct((), jnp.float32),
            transition[2],
        )
        return {**after, "seen": before["seen"] + seen}

    return extend(
        make_base(obs, act, run),
        lambda s: {"seen": jnp.zeros((1,), jnp.float32)},
        after_update=call,
    )
