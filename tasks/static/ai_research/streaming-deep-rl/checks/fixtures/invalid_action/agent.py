"""Returns an action outside the game's range after 500 steps. Expected: runs_complete fails."""

import jax.numpy as jnp
from usrl.agents.q import QLambda
from usrl.core.agent import register_agent


@register_agent("fx_invalid_action")
class Fixture(QLambda):
    def update(self, state, s, a, r, s2, terminated, truncated, key):
        state, a2, info = super().update(state, s, a, r, s2, terminated, truncated, key)
        return state, jnp.where(state["t"] > 500, self.spec.n_actions + 3, a2), info
