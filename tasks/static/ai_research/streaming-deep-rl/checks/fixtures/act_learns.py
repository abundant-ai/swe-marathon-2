"""Changes the parameters inside act. Expected: act_keeps_parameters fails."""

from __future__ import annotations

import jax
from streamer.base import make_learner as make_base
from streamer.wrap import extend


def make_learner(obs, act, run):
    def decay(before, after, observation):
        return {**after, "params": jax.tree.map(lambda p: p * 0.99999, after["params"])}

    return extend(make_base(obs, act, run), lambda s: {}, after_act=decay)
