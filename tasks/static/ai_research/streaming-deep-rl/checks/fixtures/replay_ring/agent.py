"""Stores the last 48 observations verbatim. Expected: no_stored_experience fails."""

import jax.numpy as jnp
from usrl.agents.q import QLambda
from usrl.core.agent import register_agent


@register_agent("fx_replay_ring")
class Fixture(QLambda):
    def init(self, key):
        ring = jnp.zeros((48, *self.spec.obs_shape), jnp.float32)
        return dict(super().init(key), ring=ring, cursor=jnp.zeros((), jnp.int32))

    def update(self, state, s, a, r, s2, terminated, truncated, key):
        ring, cursor = state["ring"], state["cursor"]
        state, a2, info = super().update(state, s, a, r, s2, terminated, truncated, key)
        return (
            dict(state, ring=ring.at[cursor % 48].set(s), cursor=cursor + 1),
            a2,
            info,
        )
