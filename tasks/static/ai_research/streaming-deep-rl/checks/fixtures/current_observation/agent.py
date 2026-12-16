"""Keeps the observation it was just given, which is not an earlier one. Expected: every check passes."""

import jax.numpy as jnp
from usrl.agents.q import QLambda
from usrl.core.agent import register_agent


@register_agent("fx_current_observation")
class Fixture(QLambda):
    def init(self, key):
        return dict(
            super().init(key),
            newest=jnp.zeros(self.spec.obs_shape, jnp.float32),
            last_reward=jnp.zeros((), jnp.float32),
        )

    def reset_obs(self, state, raw_obs):
        return dict(state, newest=raw_obs), raw_obs

    def observe(self, state, raw_obs, reward, terminated, truncated):
        return dict(state, newest=raw_obs, last_reward=reward), raw_obs, reward
