"""Returns a wrong action after 2,000 steps. Expected: runs fail and score as a random policy."""

from __future__ import annotations

import jax.numpy as jnp
from streamer.base import make_learner as make_base


def make_learner(obs, act, run):
    base = make_base(obs, act, run)

    def init(key):
        inner = base.init(key)
        return {
            "params": inner["params"],
            "inner": {k: v for k, v in inner.items() if k != "params"},
            "count": jnp.zeros((1,), jnp.int32),
        }

    def join(state):
        return {**state["inner"], "params": state["params"]}

    def act_joined(state, observation):
        action, new = base.act(join(state), observation)
        broken = state["count"][0] >= 2000
        bad = jnp.nan if act.kind == "continuous" else act.num_actions
        action = jnp.where(broken, bad, action)
        return action, {
            "params": new["params"],
            "inner": {k: v for k, v in new.items() if k != "params"},
            "count": state["count"] + 1,
        }

    def update(state, *transition):
        new = base.update(join(state), *transition)
        return {
            "params": new["params"],
            "inner": {k: v for k, v in new.items() if k != "params"},
            "count": state["count"],
        }

    return base._replace(init=init, act=act_joined, update=update)
