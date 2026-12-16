"""Changes the network inside act. Expected: learns_only_in_update fails."""

import jax
from usrl.agents.q import QLambda
from usrl.core.agent import register_agent


@register_agent("fx_act_learns")
class Fixture(QLambda):
    def act(self, state, obs, key):
        state, action = super().act(state, obs, key)
        return dict(
            state, q=jax.tree_util.tree_map(lambda p: p * 0.99999, state["q"])
        ), action
