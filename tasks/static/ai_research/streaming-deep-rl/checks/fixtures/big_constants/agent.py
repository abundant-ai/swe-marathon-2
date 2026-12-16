"""Embeds a table of 400,000 values in the update program. Expected: builds_for_every_game fails on the size limit."""

import jax.numpy as jnp
from usrl.agents.q import QLambda
from usrl.core.agent import register_agent


@register_agent("fx_big_constants")
class Fixture(QLambda):
    def init(self, key):
        return dict(super().init(key), probe=jnp.zeros((8,), jnp.float32))

    def update(self, state, s, a, r, s2, terminated, truncated, key):
        import numpy as np

        table = jnp.asarray(
            np.random.default_rng(0).standard_normal(400_000).astype(np.float32)
        )
        probe = state["probe"]
        state, a2, info = super().update(state, s, a, r, s2, terminated, truncated, key)
        index = jnp.argmax(s.reshape(-1)) * 8
        return dict(state, probe=probe + table[index : index + 8] * r), a2, info
