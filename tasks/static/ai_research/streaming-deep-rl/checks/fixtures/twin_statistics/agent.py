"""Keeps the same running observation mean twice, updated outside update. Expected: every check passes."""

import jax.numpy as jnp
from usrl.agents.q import QLambda
from usrl.core.agent import register_agent


@register_agent("fx_twin_statistics")
class Fixture(QLambda):
    def init(self, key):
        zeros = jnp.zeros(self.spec.obs_shape, jnp.float32)
        return dict(
            super().init(key),
            mean_a=zeros,
            mean_b=zeros,
            seen=jnp.zeros((), jnp.float32),
        )

    def observe(self, state, raw_obs, reward, terminated, truncated):
        seen = state["seen"] + 1.0
        mean_a = state["mean_a"] + (raw_obs - state["mean_a"]) / seen
        mean_b = state["mean_b"] + (raw_obs - state["mean_b"]) / seen
        return dict(state, mean_a=mean_a, mean_b=mean_b, seen=seen), raw_obs, reward
