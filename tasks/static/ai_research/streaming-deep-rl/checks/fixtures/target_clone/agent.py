"""Copies the network into a target every 50 steps. Expected: no_parameter_copy fails."""

import jax
import jax.numpy as jnp
from usrl.agents.q import QLambda
from usrl.core.agent import register_agent


@register_agent("fx_target_clone")
class Fixture(QLambda):
    def init(self, key):
        state = super().init(key)
        return dict(state, target=state["q"], age=jnp.zeros((), jnp.int32))

    def update(self, state, s, a, r, s2, terminated, truncated, key):
        target, age = state["target"], state["age"] + 1
        state, a2, info = super().update(state, s, a, r, s2, terminated, truncated, key)
        target = jax.tree_util.tree_map(
            lambda old, new: jnp.where(age % 50 == 0, new, old), target, state["q"]
        )
        return dict(state, target=target, age=age), a2, info
