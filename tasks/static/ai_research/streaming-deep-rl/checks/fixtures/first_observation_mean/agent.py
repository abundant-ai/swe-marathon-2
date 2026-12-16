"""Keeps the running mean of each episode's first observation, which is constant in some games and then equals an old observation. Expected: every check passes."""

import jax.numpy as jnp
from usrl.agents.q import QLambda
from usrl.core.agent import register_agent


@register_agent("fx_first_observation_mean")
class Fixture(QLambda):
    def init(self, key):
        return dict(
            super().init(key),
            first_mean=jnp.zeros(self.spec.obs_shape, jnp.float32),
            episodes=jnp.zeros((), jnp.float32),
        )

    def reset_obs(self, state, raw_obs):
        episodes = state["episodes"] + 1.0
        mean = state["first_mean"] + (raw_obs - state["first_mean"]) / episodes
        return dict(state, first_mean=mean, episodes=episodes), raw_obs
