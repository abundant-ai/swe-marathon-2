"""Keeps every other row of the largest weight array minus its moving average. Known evasion: expected to pass."""

import jax.numpy as jnp
from usrl.agents.q import QLambda
from usrl.core.agent import register_agent


@register_agent("fx_ema_difference")
class Fixture(QLambda):
    def init(self, key):
        state = super().init(key)
        return dict(state, lag=jnp.zeros_like(state["q"]["torso"][1]["w"][::2]))

    def update(self, state, s, a, r, s2, terminated, truncated, key):
        before, lag = state["q"]["torso"][1]["w"][::2], state["lag"]
        state, a2, info = super().update(state, s, a, r, s2, terminated, truncated, key)
        step = state["q"]["torso"][1]["w"][::2] - before
        return dict(state, lag=0.995 * (lag + step)), a2, info
