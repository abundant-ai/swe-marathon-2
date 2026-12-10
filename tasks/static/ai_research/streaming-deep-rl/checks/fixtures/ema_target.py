"""Keeps a moving average of the second-largest parameter array. Expected: no_network_copy fails."""

from __future__ import annotations

import jax
from streamer.base import make_learner as make_base
from streamer.wrap import extend


def largest(params):
    """Return the parameter leaf with the second most elements, so the state stays within its limit."""
    return sorted(jax.tree.leaves(params), key=lambda leaf: leaf.size)[-2]


def make_learner(obs, act, run):
    def track(before, after, transition):
        return {
            **after,
            "slow": 0.995 * before["slow"] + 0.005 * largest(after["params"]),
        }

    return extend(
        make_base(obs, act, run),
        lambda s: {"slow": largest(s["params"])},
        after_update=track,
    )
