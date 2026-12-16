"""Worked example 1: Q(λ) for discrete actions.

``q_lambda`` is semi-gradient TD(λ) on an action-value network with ε-greedy behaviour.
Its configuration:

* ``backup``: "max" (Q-learning) | "sampled" (SARSA) | "expected"   (core/signals.py)
* ``act_first``: True  = a′ is chosen on s′ with pre-update parameters;
                 False = a′ is chosen after the update.
  "sampled" needs a′ for the target, so it always acts first.
* ``trace_cut``: Watkins's rule for an exploratory action.  The action in question is
  a′ when acting first, else the action just taken.
  "after"  = traces cleared after this update;  "before" = old trace dropped before
  this step's gradient is added;  "none" = cut only at episode end (SARSA).
* ``optimizer`` / ``optimizer_kwargs``: the update operator (core/operator.py).
* ``epsilon_start``, ``epsilon_end``, ``exploration_fraction``, ``total_steps``.
"""

from __future__ import annotations

import jax
import jax.numpy as jnp

from .. import nets
from ..config import num
from ..core import signals as S
from ..core.agent import (
    Agent,
    Signal,
    Term,
    linear_schedule,
    register_agent,
    tree_select,
)


@register_agent("q_lambda")
class QLambda(Agent):
    def __init__(self, cfg, spec):
        super().__init__(cfg, spec)
        if spec.action_kind != "discrete":
            raise ValueError(f"{type(self).__name__} needs a discrete action space")
        self.backup = cfg.get("backup", "max")
        self.act_first = bool(cfg.get("act_first", True)) or self.backup == "sampled"
        self.trace_cut = cfg.get("trace_cut", "after")
        if self.backup not in S.BACKUPS or self.trace_cut not in ("after", "before", "none"):
            raise ValueError(f"unknown backup {self.backup!r} or trace_cut {self.trace_cut!r}")
        self.add("q", self.make_net([spec.n_actions]), self.make_op("q"))
        self.eps_start = num(cfg.get("epsilon_start", 1.0))
        self.eps_end = num(cfg.get("epsilon_end", 0.01))
        self.eps_duration = num(cfg.get("exploration_fraction", 0.2)) * num(cfg["total_steps"])

    def init_extra(self, state):
        return dict(state, t=jnp.zeros((), jnp.int32), last_nongreedy=jnp.zeros((), bool))

    # ---- estimator -----------------------------------------------------------
    def q(self, params, obs):
        return nets.net_apply(self.nets["q"], params, obs)[0]

    def predict(self, params, tr):
        return self.q(params, tr.s)[tr.a]

    def bootstrap(self, params, tr, a2=None, eps=0.0):
        return S.BACKUPS[self.backup](self.q(params, tr.s2), a2, eps)

    # ---- 4 behaviour: ε-greedy -----------------------------------------------
    def epsilon(self, t):
        return linear_schedule(self.eps_start, self.eps_end, self.eps_duration, t)

    def act(self, state, obs, key):
        t = state["t"] + 1
        k1, k2 = jax.random.split(key)
        greedy = jnp.argmax(self.q(state["q"], obs)).astype(jnp.int32)
        rand = jax.random.randint(k2, (), 0, self.spec.n_actions, jnp.int32)
        explore = jax.random.uniform(k1) < self.epsilon(t)
        nongreedy = jnp.logical_and(explore, rand != greedy)
        return dict(state, t=t, last_nongreedy=nongreedy), jnp.where(explore, rand, greedy)

    def next_action(self, state, tr, key):
        st, a2 = self.act(state, tr.s2, key)
        if not self.act_first:   # nothing is drawn at an episode end; the runner acts after the reset
            return tree_select(tr.done, state, st), a2
        # acting first: the ε schedule advances only where an action is needed
        # (max: not at an episode end; sampled: not at termination)
        skip = tr.done if self.backup == "max" else tr.terminated
        return dict(st, t=jnp.where(skip, state["t"], st["t"]),
                    last_nongreedy=jnp.logical_and(st["last_nongreedy"], ~tr.done)), a2

    # ---- 1 signal --------------------------------------------------------------
    def signal(self, state, tr, a2, key):
        eps = self.epsilon(state["t"])
        state, delta, value, grad = S.td_error(
            self, state, "q", tr, lambda p: self.predict(p, tr), lambda p: self.bootstrap(p, tr, a2, eps))
        cut = state["last_nongreedy"]
        reset, rho = tr.done, 1.0
        if self.trace_cut == "after":
            reset = jnp.logical_or(tr.done, cut)
        elif self.trace_cut == "before":
            rho = 1.0 - cut.astype(self.dtype)
        return state, Signal(delta, value, reset, rho, grad)

    # ---- 2 terms ---------------------------------------------------------------
    def terms(self, state, tr, sig, key):
        return state, {"q": Term(sig.aux, sig.delta, sig.reset, sig.rho)}, {}
