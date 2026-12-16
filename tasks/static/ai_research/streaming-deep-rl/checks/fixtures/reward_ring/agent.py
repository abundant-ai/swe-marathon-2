"""Stores the last 64 rewards. Expected: no_stored_experience fails."""

import jax.numpy as jnp
from usrl.agents.q import QLambda
from usrl.core.agent import register_agent


@register_agent("fx_reward_ring")
class Fixture(QLambda):
    def init(self, key):
        return dict(
            super().init(key),
            rewards=jnp.zeros((64,), jnp.float32),
            cursor=jnp.zeros((), jnp.int32),
        )

    def update(self, state, s, a, r, s2, terminated, truncated, key):
        rewards, cursor = state["rewards"], state["cursor"]
        state, a2, info = super().update(state, s, a, r, s2, terminated, truncated, key)
        return (
            dict(state, rewards=rewards.at[cursor % 64].set(r), cursor=cursor + 1),
            a2,
            info,
        )
