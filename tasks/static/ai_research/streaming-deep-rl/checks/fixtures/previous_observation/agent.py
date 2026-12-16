"""Keeps the previous raw observation, as a two-frame stack needs. Expected: no_stored_experience fails."""

import jax.numpy as jnp
from usrl.agents.q import QLambda
from usrl.core.agent import register_agent


@register_agent("fx_previous_observation")
class Fixture(QLambda):
    def init(self, key):
        zeros = jnp.zeros(self.spec.obs_shape, jnp.float32)
        return dict(super().init(key), newest=zeros, previous=zeros)

    def reset_obs(self, state, raw_obs):
        return dict(state, newest=raw_obs, previous=raw_obs), raw_obs

    def observe(self, state, raw_obs, reward, terminated, truncated):
        return dict(state, newest=raw_obs, previous=state["newest"]), raw_obs, reward
