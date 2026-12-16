"""Fills the network with NaN after 500 steps. Expected: runs_complete fails."""

import jax
import jax.numpy as jnp
from usrl.agents.q import QLambda
from usrl.core.agent import register_agent


@register_agent("fx_nan_action")
class Fixture(QLambda):
    def update(self, state, s, a, r, s2, terminated, truncated, key):
        state, a2, info = super().update(state, s, a, r, s2, terminated, truncated, key)
        broken = jax.tree_util.tree_map(
            lambda p: jnp.where(state["t"] > 500, jnp.nan, p), state["q"]
        )
        return dict(state, q=broken), a2, info
