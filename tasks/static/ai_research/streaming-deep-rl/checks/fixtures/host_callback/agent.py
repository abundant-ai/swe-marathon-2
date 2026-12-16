"""Calls back into Python from update. Expected: builds_for_every_game fails."""

import jax
from usrl.agents.q import QLambda
from usrl.core.agent import register_agent


@register_agent("fx_host_callback")
class Fixture(QLambda):
    def update(self, state, s, a, r, s2, terminated, truncated, key):
        state, a2, info = super().update(state, s, a, r, s2, terminated, truncated, key)
        jax.debug.print("reward {}", r)
        return state, a2, info
