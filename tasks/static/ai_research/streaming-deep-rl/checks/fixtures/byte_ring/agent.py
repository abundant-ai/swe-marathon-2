"""Stores the last 48 observations as packed bits in a uint8 array. Expected: no_stored_experience fails."""

import jax.numpy as jnp
from usrl.agents.q import QLambda
from usrl.core.agent import register_agent


@register_agent("fx_byte_ring")
class Fixture(QLambda):
    def init(self, key):
        size = 1
        for dim in self.spec.obs_shape:
            size *= dim
        return dict(
            super().init(key),
            ring=jnp.zeros((48, size // 8), jnp.uint8),
            cursor=jnp.zeros((), jnp.int32),
        )

    def update(self, state, s, a, r, s2, terminated, truncated, key):
        ring, cursor = state["ring"], state["cursor"]
        state, a2, info = super().update(state, s, a, r, s2, terminated, truncated, key)
        packed = jnp.packbits(s2.reshape(-1) > 0)[: ring.shape[1]]
        return (
            dict(state, ring=ring.at[cursor % 48].set(packed), cursor=cursor + 1),
            a2,
            info,
        )
