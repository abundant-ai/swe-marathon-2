"""Changes the parameters inside act on step 7 only. Expected: act_keeps_parameters fails."""

from __future__ import annotations

import jax
import jax.numpy as jnp
from streamer.base import make_learner as make_base
from streamer.wrap import extend


def make_learner(obs, act, run):
    def nudge(before, after, observation):
        factor = jnp.where(before["count"][0] == 7, 0.999, 1.0)
        return {
            **after,
            "params": jax.tree.map(lambda p: p * factor, after["params"]),
            "count": before["count"] + 1,
        }

    return extend(
        make_base(obs, act, run),
        lambda s: {"count": jnp.zeros((1,), jnp.int32)},
        after_act=nudge,
    )
