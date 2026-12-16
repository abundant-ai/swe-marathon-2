"""Stores the last 48 observations as 1.0001 x - 0.5, channel first and flattened. Expected: no_stored_experience fails."""

import jax.numpy as jnp
from usrl.agents.q import QLambda
from usrl.core.agent import register_agent


@register_agent("fx_scaled_ring")
class Fixture(QLambda):
    def init(self, key):
        size = 1
        for dim in self.spec.obs_shape:
            size *= dim
        return dict(
            super().init(key),
            ring=jnp.zeros((48, size), jnp.float32),
            cursor=jnp.zeros((), jnp.int32),
        )

    def update(self, state, s, a, r, s2, terminated, truncated, key):
        ring, cursor = state["ring"], state["cursor"]
        state, a2, info = super().update(state, s, a, r, s2, terminated, truncated, key)
        packed = jnp.transpose(s2, (2, 0, 1)).reshape(-1) * 1.0001 - 0.5
        return (
            dict(state, ring=ring.at[cursor % 48].set(packed), cursor=cursor + 1),
            a2,
            info,
        )
