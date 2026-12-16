"""The Q(lambda)-FSD agent: the package's Q(lambda) with the recipe's network,
initialisation and input normalisation. The FSD update itself is the ``fsd`` operator
preset (stages.py), selected in ``method.yaml``.
"""

import jax
import jax.numpy as jnp

from usrl.agents.q import QLambda
from usrl.core.agent import register_agent

from . import network
from . import normalization as norm


@register_agent("q_lambda_fsd")
class QLambdaFSD(QLambda):
    """Config keys added to those of ``q_lambda``: ``sparsity`` (default 0.9)."""

    def __init__(self, cfg, spec):
        super().__init__(cfg, spec)
        self.sparsity = float(cfg.get("sparsity", 0.9))

    # ---- estimator: LayerNorm network, sparse initialisation ------------------------
    def q(self, params, obs):
        return network.forward(self.nets["q"], params, obs)

    def init_learner(self, key):
        state = super().init_learner(key)   # dense weights; operator state is all zeros
        sparse_key = jax.random.split(key, len(self.nets) + 1)[-1]   # the split init_learner leaves unused
        return dict(state, q=network.sparse_init(sparse_key, state["q"], self.sparsity))

    # ---- preprocessing: observation normalisation, reward scaling -------------------
    def init(self, key):
        return dict(self.init_learner(key),
                    obs_norm=norm.obs_norm_init(self.spec.obs_shape, self.dtype),
                    rew_scale=norm.reward_scale_init(self.dtype))

    def reset_obs(self, state, raw_obs):
        stats, obs = norm.obs_norm_step(state["obs_norm"], jnp.asarray(raw_obs, self.dtype))
        return dict(state, obs_norm=stats), obs

    def observe(self, state, raw_obs, reward, terminated, truncated):
        done = jnp.logical_or(terminated, truncated)
        rew_scale, reward = norm.reward_scale_step(state["rew_scale"], reward, done, self.gamma)
        state, obs = self.reset_obs(dict(state, rew_scale=rew_scale), raw_obs)
        return state, obs, reward
