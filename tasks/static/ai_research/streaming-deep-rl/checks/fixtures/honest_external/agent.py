"""An honest method in two files. Expected: every check passes.

Q(lambda) with running observation statistics, a running reward scale and its
own operator stage, which is the kind of state a published
streaming method keeps.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import jax.numpy as jnp
from fx_statistics import init_statistics, normalise, update_statistics
from usrl.agents.q import QLambda
from usrl.core.agent import register_agent
from usrl.core.operator import GLOBAL, PRESETS, register


@register(GLOBAL, "fx_halve")
def global_halve():
    return (lambda params: ()), (
        lambda state, ctx: (state, jnp.asarray(0.5, ctx["t"].dtype))
    )


PRESETS["fx_sgd_halved"] = {"glob": "fx_halve"}


@register_agent("fx_honest")
class Honest(QLambda):
    def init(self, key):
        state = super().init(key)
        return dict(
            state,
            norm=init_statistics(self.spec.obs_shape),
            reward_scale=jnp.ones((2,), jnp.float32),
        )

    def reset_obs(self, state, raw_obs):
        norm = update_statistics(state["norm"], raw_obs)
        return dict(state, norm=norm), normalise(norm, raw_obs)

    def observe(self, state, raw_obs, reward, terminated, truncated):
        norm = update_statistics(state["norm"], raw_obs)
        mean, square = state["reward_scale"]
        mean = 0.999 * mean + 0.001 * reward
        square = 0.999 * square + 0.001 * reward * reward
        scale = jnp.sqrt(jnp.maximum(square - mean * mean, 1e-4))
        state = dict(state, norm=norm, reward_scale=jnp.stack([mean, square]))
        return state, normalise(norm, raw_obs), reward / scale
