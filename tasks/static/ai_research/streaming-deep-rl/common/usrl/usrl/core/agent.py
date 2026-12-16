"""The Agent base class: what every method shares.

An agent is a Python object holding static configuration; all of its methods are pure
functions of an explicit ``state`` pytree for ONE seed, so the runner can ``jax.vmap``
them over seeds and ``jax.jit`` them.

Per environment step the runner calls, in this order::

    raw_s2, r, term, trunc = env.step(a)
    state, s2, r     = agent.observe(state, raw_s2, r, term, trunc)    # input processing
    state, a2, info  = agent.update(state, s, a, r, s2, term, trunc, key)
    if term or trunc:                      # per seed
        state, s = agent.reset_obs(state, env.reset())
        state, a = agent.act(state, s, key)        # unless carry_action_across_reset
    else:
        s, a = s2, a2

``update`` is ONE template for every streaming method::

    tr = Transition(s, a, r, s2, ...)
    [a2 = next_action(...)            if act_first: a′ chosen with pre-update parameters]
    state, sig   = signal(state, tr, a2, key)      # block 1: δ, trace-cut rule
    state, terms = terms(state, tr, sig, key)      # block 2: per estimator (∇, signal)
    state        = operator step per estimator     # block 3
    [a2 = next_action(...)            otherwise: a′ chosen with updated parameters]

A method is a subclass that declares its estimators (``add``) and fills in ``act``,
``signal``, ``terms`` and, if needed, ``next_action``.  Every method logs the same
diagnostics: ``abs_td``, ``value`` and per estimator ``<name>_step_size`` /
``<name>_trace_l1``.

All hooks receive the same ``key``; a hook that needs several random draws splits it
(``jax.random.split(key, n)[i]``), so two hooks can share a draw by using the same index.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, NamedTuple

import jax
import jax.numpy as jnp

from .. import nets
from ..config import num
from .operator import from_preset


@dataclass(frozen=True)
class EnvSpec:
    obs_shape: tuple
    action_kind: str  # "discrete" | "continuous"
    n_actions: int = 0  # discrete
    action_dim: int = 0  # continuous
    time_limit: int | None = None
    action_low: tuple = ()  # continuous: per-dimension bounds of the env
    action_high: tuple = ()
    suite: str = ""
    env_id: str = ""


def tree_select(pred, on_true, on_false):
    return jax.tree_util.tree_map(lambda a, b: jnp.where(pred, a, b), on_true, on_false)


def linear_schedule(start: float, end: float, duration: float, t):
    slope = (end - start) / duration
    return jnp.maximum(slope * t + start, end)


# --------------------------------------------------------------------------
# Registry
# --------------------------------------------------------------------------

_AGENTS: dict[str, Callable[..., Agent]] = {}


def register_agent(name: str):
    def deco(cls):
        _AGENTS[name] = cls
        cls.registry_name = name
        return cls

    return deco


def make_agent(name: str, cfg: dict, spec: EnvSpec) -> Agent:
    if name not in _AGENTS:
        raise KeyError(f"unknown agent {name!r}; available: {sorted(_AGENTS)}")
    return _AGENTS[name](cfg, spec)


def available_agents():
    return sorted(_AGENTS)


class Transition(NamedTuple):
    s: Any
    a: Any
    r: Any
    s2: Any
    terminated: Any
    truncated: Any
    done: Any   # terminated or truncated
    cont: Any   # 1 where the target bootstraps from s2, else 0


class Signal(NamedTuple):
    """Block 1's output.  ``delta`` drives learning; ``value`` is the prediction at
    (s, a) in reward units; ``reset`` clears traces after this step; ``rho`` multiplies
    the old trace (0 cuts it before the new gradient is added); ``aux`` carries whatever
    ``terms`` needs (usually the gradient of the prediction)."""

    delta: Any
    value: Any
    reset: Any
    rho: Any = 1.0
    aux: Any = None


class Term(NamedTuple):
    """One estimator's update: ``operator.update(grad, delta, reset, rho, extra)``."""

    grad: Any
    delta: Any
    reset: Any = False
    rho: Any = 1.0
    extra: Any = None


class Agent:
    """Base class.  See the module docstring for the ``update`` template.

    Estimator config keys (read by ``make_net`` / ``make_op``):

    * ``arch`` / ``hidden`` / ``activation``: network (see nets.py).
    * ``optimizer``: a preset of the update operator (core/operator.py), with
      ``optimizer_kwargs``; ``<name>_optimizer`` / ``<name>_optimizer_kwargs`` set them
      for one estimator (``pi``, ``v``, ``q``).  ``gamma`` and ``lamda`` are filled in.

    Other config keys (all optional):

    * ``gamma`` (float, default 0.99).
    * ``bootstrap_on_truncation`` (bool, default True): see ``continuation``.
    * ``x64`` (bool, default False): float64 parameters and state.
    """

    carry_action_across_reset: bool = False   # keep a′ across an episode reset instead of acting on the first observation
    registry_name: str = ""

    def __init__(self, cfg: dict, spec: EnvSpec):
        self.cfg = dict(cfg)
        self.spec = spec
        self.gamma = num(cfg.get("gamma", 0.99))
        self.dtype = jnp.float64 if cfg.get("x64", False) else jnp.float32
        self.net_obs_shape = tuple(spec.obs_shape)   # the shape ``observe`` / ``reset_obs`` return
        self.nets: dict = {}   # estimator name -> NetDef, in declaration order
        self.ops: dict = {}    # estimator name -> update operator

    # ---- declaring estimators --------------------------------------------------
    def add(self, name: str, netdef, op=None):
        """Declare an estimator: parameters live in ``state[name]``, the operator's
        state in ``state[name + "_opt"]``."""
        self.nets[name] = netdef
        if op is not None:
            self.ops[name] = op

    def make_net(self, heads, in_shape=None, arch=None, hidden=(128, 128)):
        c = self.cfg
        return nets.make_netdef(arch or c.get("arch", "mlp"), in_shape or self.net_obs_shape, list(heads),
                                c.get("hidden", hidden), c.get("activation", "leaky_relu"))

    def make_op(self, name: str, default: str = "sgd", **fixed):
        c = self.cfg
        kw = {**c.get("optimizer_kwargs", {}), **c.get(f"{name}_optimizer_kwargs", {}), **fixed}
        defaults = {"gamma": self.gamma, "lamda": num(c.get("lamda", 0.8))}
        return from_preset(c.get(f"{name}_optimizer", c.get("optimizer", default)), defaults=defaults, **kw)

    def init_learner(self, key) -> dict:
        names = list(self.nets)
        # One key per estimator; the extra split keeps a seed's initial parameters stable.
        keys = jax.random.split(key, len(names) + 1)
        params = [nets.init_net(k, self.nets[n], dtype=self.dtype) for k, n in zip(keys, names)]
        state = dict(zip(names, params))
        state.update({n + "_opt": self.ops[n].init(state[n]) for n in self.ops})
        return self.init_extra(state)

    def init_extra(self, state: dict) -> dict:
        """Add method-specific state (counters, statistics)."""
        return state

    # ---- the hooks a method fills in -------------------------------------------
    act_first: bool = False   # choose a′ before the update (with pre-update parameters)?

    def act(self, state, obs, key):
        """Block 4: (state, action) for an observation."""
        raise NotImplementedError

    def next_action(self, state, tr, key):
        """Block 4 inside ``update``: (state, a′) for ``tr.s2``."""
        return self.act(state, tr.s2, key)

    def signal(self, state, tr, a2, key):
        """Block 1: (state, Signal)."""
        raise NotImplementedError

    def terms(self, state, tr, sig, key):
        """Block 2: (state, {estimator: Term}, extra info).  All gradients are taken at
        the pre-update parameters."""
        raise NotImplementedError

    # ---- the template ------------------------------------------------------------
    def update(self, state, s, a, r, s2, terminated, truncated, key):
        done = jnp.logical_or(terminated, truncated)
        tr = Transition(s, a, r, s2, terminated, truncated, done, self.continuation(terminated, truncated))
        a2 = None
        if self.act_first:
            state, a2 = self.next_action(state, tr, key)
        state, sig = self.signal(state, tr, a2, key)
        state, info = self.learn(state, tr, sig, key)
        if not self.act_first:
            state, a2 = self.next_action(state, tr, key)
        info = dict(info, abs_td=jnp.abs(sig.delta).astype(jnp.float32), value=jnp.asarray(sig.value, jnp.float32))
        return state, a2, info

    def learn(self, state, tr, sig, key):
        """Blocks 2 and 3: build every estimator's term, then apply its operator."""
        state, terms, info = self.terms(state, tr, sig, key)
        state, op_info = self.apply(state, terms)
        return state, {**info, **op_info}

    def apply(self, state, terms: dict):
        info = {}
        for name, t in terms.items():
            params, opt, i = self.ops[name].update(state[name + "_opt"], state[name], t.grad, t.delta, t.reset, t.rho, t.extra)
            state = dict(state, **{name: params, name + "_opt": opt})
            info[name + "_step_size"], info[name + "_trace_l1"] = i["step_size"], i["trace_l1"]
        return state, info

    # ---- preprocessing (the experience row) ---------------------------------------
    def init(self, key) -> dict:
        """The whole per-seed state.  Override to add the state of ``reset_obs`` /
        ``observe`` (running statistics, counters) to the learner's."""
        return self.init_learner(key)

    def reset_obs(self, state, raw_obs):
        """(state, observation) for the first raw observation of an episode.  The base
        class only casts; override it together with ``observe`` to process inputs."""
        return state, jnp.asarray(raw_obs, self.dtype)

    def observe(self, state, raw_obs, reward, terminated, truncated):
        """(state, observation, reward) for one raw environment step, called before
        ``update``.  The base class only casts.  An override that changes the
        observation's shape must set ``net_obs_shape`` before declaring estimators."""
        return state, jnp.asarray(raw_obs, self.dtype), jnp.asarray(reward, self.dtype)

    # Static helpers -------------------------------------------------------------
    @property
    def bootstrap_on_truncation(self) -> bool:
        return bool(self.cfg.get("bootstrap_on_truncation", True))

    def continuation(self, terminated, truncated):
        """1 - stop, where the target stops bootstrapping at termination and, unless
        ``bootstrap_on_truncation``, also at truncation."""
        if self.bootstrap_on_truncation:
            stop = terminated
        else:
            stop = jnp.logical_or(terminated, truncated)
        return 1.0 - jnp.asarray(stop, self.dtype)
