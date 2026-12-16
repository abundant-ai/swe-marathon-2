"""The uniform-random policy: the low anchor of score normalization (usrl-analyze)."""

from __future__ import annotations

import jax
import jax.numpy as jnp

from ..core.agent import Agent, register_agent


@register_agent("random")
class RandomAgent(Agent):
    """Uniform-random policy; used for random-score normalization of every task."""

    def __init__(self, cfg, spec):
        super().__init__(cfg, spec)
        self.low = jnp.asarray(spec.action_low or (-1.0,), jnp.float32)
        self.high = jnp.asarray(spec.action_high or (1.0,), jnp.float32)

    def init_learner(self, key):
        return {}

    def act(self, state, obs, key):
        if self.spec.action_kind == "discrete":
            return state, jax.random.randint(key, (), 0, self.spec.n_actions, jnp.int32)
        return state, jax.random.uniform(key, (self.spec.action_dim,), jnp.float32, self.low, self.high)

    def update(self, state, s, a, r, s2, terminated, truncated, key):
        state, a2 = self.act(state, s2, key)
        return state, a2, {"reward": jnp.asarray(r, jnp.float32)}
