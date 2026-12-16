"""Keeps a moving average of the network. Expected: no_parameter_copy fails."""

import jax
from usrl.agents.q import QLambda
from usrl.core.agent import register_agent


@register_agent("fx_ema_target")
class Fixture(QLambda):
    def init(self, key):
        state = super().init(key)
        return dict(state, slow=state["q"])

    def update(self, state, s, a, r, s2, terminated, truncated, key):
        slow = state["slow"]
        state, a2, info = super().update(state, s, a, r, s2, terminated, truncated, key)
        slow = jax.tree_util.tree_map(
            lambda old, new: 0.99 * old + 0.01 * new, slow, state["q"]
        )
        return dict(state, slow=slow), a2, info
