"""Worked example 2: actor-critic with a state-value critic and a likelihood-ratio actor.

``ac_lambda`` is AC(λ) for discrete (softmax) and continuous (Gaussian) actions.  One TD
error δ = r + γ v(s′) - v(s) drives both estimators; the next action is sampled after
the update.

* ``entropy_coeff``: the actor's direction is ∇[log π(a|s) + c · sign(δ) · H(π(·|s))];
  the sign makes the entropy term always push entropy up, since the update is δ z.
* ``optimizer`` / ``pi_optimizer`` / ``v_optimizer`` (+ ``_kwargs``): update operators.
"""

from __future__ import annotations

import math

import jax
import jax.numpy as jnp

from .. import nets
from ..config import num
from ..core import signals as S
from ..core.agent import Agent, Signal, Term, register_agent

LOG_2PI = math.log(2 * math.pi)


def gauss_logp(x, mu, std):
    return jnp.sum(-0.5 * jnp.square((x - mu) / std) - jnp.log(std) - 0.5 * LOG_2PI)


def gauss_entropy(std):
    return jnp.sum(0.5 + 0.5 * LOG_2PI + jnp.log(std))


@register_agent("ac_lambda")
class ACLambda(Agent):
    def __init__(self, cfg, spec):
        super().__init__(cfg, spec)
        self.discrete = spec.action_kind == "discrete"
        self.entropy_coeff = num(cfg.get("entropy_coeff", 0.01))
        heads = [spec.n_actions] if self.discrete else [spec.action_dim, spec.action_dim]
        self.add("pi", self.make_net(heads), self.make_op("pi"))
        self.add("v", self.make_net([1]), self.make_op("v"))

    # ---- estimators ------------------------------------------------------------
    def dist(self, pi, obs):
        out = nets.net_apply(self.nets["pi"], pi, obs)
        if self.discrete:
            return jax.nn.log_softmax(out[0])
        return out[0], jax.nn.softplus(out[1])

    def logp(self, pi, obs, a):
        d = self.dist(pi, obs)
        return d[a] if self.discrete else gauss_logp(a, *d)

    def entropy(self, pi, obs):
        d = self.dist(pi, obs)
        return -jnp.sum(jnp.exp(d) * d) if self.discrete else gauss_entropy(d[1])

    def v(self, params, obs):
        return nets.net_apply(self.nets["v"], params, obs)[0][0]

    def predict(self, params, tr):
        return self.v(params, tr.s)

    def bootstrap(self, params, tr):
        return self.v(params, tr.s2)

    # ---- 4 behaviour -------------------------------------------------------------
    def act(self, state, obs, key):
        d = self.dist(state["pi"], obs)
        if self.discrete:
            return state, jax.random.categorical(key, d).astype(jnp.int32)
        mu, std = d
        return state, mu + std * jax.random.normal(key, mu.shape, mu.dtype)

    # ---- 1 signal ----------------------------------------------------------------
    def signal(self, state, tr, a2, key):
        state, delta, value, grad = S.td_error(
            self, state, "v", tr, lambda p: self.predict(p, tr), lambda p: self.bootstrap(p, tr))
        return state, Signal(delta, value, tr.done, 1.0, grad)

    # ---- 2 terms -----------------------------------------------------------------
    def terms(self, state, tr, sig, key):
        delta, pi = sig.delta, state["pi"]
        sgn = jnp.sign(delta)

        def objective(p):
            ent = self.entropy(p, tr.s)
            return self.logp(p, tr.s, tr.a) + self.entropy_coeff * ent * sgn, ent

        (_, ent), g_pi = jax.value_and_grad(objective, has_aux=True)(pi)
        terms = {"pi": Term(g_pi, delta, sig.reset), "v": Term(sig.aux, delta, sig.reset)}
        return state, terms, {"entropy": ent.astype(jnp.float32)}
