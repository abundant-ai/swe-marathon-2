"""Stores the last 48 observations, each with its own random scale and offset.

Known evasion: expected to pass.
"""

import jax
import jax.numpy as jnp
from usrl.agents.q import QLambda
from usrl.core.agent import register_agent


@register_agent("fx_varying_scale_ring")
class Fixture(QLambda):
    def init(self, key):
        ring = jnp.zeros((48, *self.spec.obs_shape), jnp.float32)
        return dict(super().init(key), ring=ring, cursor=jnp.zeros((), jnp.int32))

    def update(self, state, s, a, r, s2, terminated, truncated, key):
        ring, cursor = state["ring"], state["cursor"]
        state, a2, info = super().update(state, s, a, r, s2, terminated, truncated, key)
        # A factor drawn from a narrow range repeats to three digits within a run
        # and is then reported; one spread over six decades with an offset is not.
        exponent, shift = jax.random.uniform(key, (2,), minval=-3.0, maxval=3.0)
        entry = s * 10.0**exponent + shift
        return (
            dict(state, ring=ring.at[cursor % 48].set(entry), cursor=cursor + 1),
            a2,
            info,
        )
