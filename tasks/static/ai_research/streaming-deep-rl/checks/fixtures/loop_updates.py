"""Applies the reference update inside a loop. Expected: size_limits fails on the loop."""

from __future__ import annotations

import jax
from streamer.base import make_learner as make_base


def make_learner(obs, act, run):
    base = make_base(obs, act, run)

    def update(state, *transition):
        return jax.lax.fori_loop(0, 6, lambda _, s: base.update(s, *transition), state)

    return base._replace(update=update)
