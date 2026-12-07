"""JAX mirror of the environments, the learner, and the expression language.

Everything here works on fixed-shape arrays, so it can be ``jax.jit``-ed and
``jax.vmap``-ed over seeds, instances of the same shape, or rule parameters.
Shapes that must be static (number of episodes, horizon, number of batches)
are Python integers.

- ``tables(mdp)`` converts a ``FiniteMDP`` into a ``Tables`` pytree. The
  terminal state is the extra index S, whose values are always 0.
- ``sample_batch(key, tab, behavior, n, horizon)`` samples n episodes padded
  to ``horizon`` steps.
- ``step_inputs(batch, Q, pi, mu)`` builds the step inputs as a dict of arrays
  with the same names as ``rulelab.types.StepInputs``.
- ``compile_rule(rule)`` turns a ``rulelab.symbolic.Rule`` into a function of
  that dict returning ``(G, w)``.
- ``update(Q, counts, batch, G, w)`` is the learner's update.
- ``lifetime(...)`` runs a whole learner lifetime with ``lax.scan`` and returns
  its error curve; the rule enters as ``rule_fn(params, inputs) -> (G, w)``, so
  you can differentiate with respect to ``params`` or vmap over them.

Sampling uses JAX's random numbers, so episodes differ from the NumPy sampler
for the same seed; the distributions are the same. Precision follows JAX's
setting (float32 unless ``jax_enable_x64`` is on).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, NamedTuple

import jax
import jax.numpy as jnp
import numpy as np

from ..learner import BATCH_EPISODES, STEP_EXPONENT
from ..mdp import TERMINAL, FiniteMDP
from ..symbolic import EXP_CAP, TINY, Const, Expr, Op, Rule, Var
from ..types import BOOTSTRAP, FIELDS

Array = jax.Array


class Tables(NamedTuple):
    """An MDP as arrays; index S is the absorbing terminal state.

    Attributes:
        next_state: int32 ``(S + 1, A, K)``.
        prob: ``(S + 1, A, K)``.
        reward: ``(S + 1, A, K)``.
        noise: scalar reward noise standard deviation.
        gamma: scalar discount.
        start: ``(S + 1,)`` start distribution (0 on the terminal state).
    """

    next_state: Array
    prob: Array
    reward: Array
    noise: Array
    gamma: Array
    start: Array


def tables(mdp: FiniteMDP) -> Tables:
    """Convert an MDP into ``Tables``."""
    S, A, K = mdp.next_state.shape
    nxt = np.where(mdp.next_state == TERMINAL, S, mdp.next_state)
    nxt = np.concatenate([nxt, np.full((1, A, K), S)], axis=0).astype(np.int32)
    prob = np.concatenate([mdp.prob, np.zeros((1, A, K))], axis=0)
    prob[S, :, 0] = 1.0
    reward = np.concatenate([mdp.reward, np.zeros((1, A, K))], axis=0)
    start = np.append(mdp.start, 0.0)
    return Tables(jnp.asarray(nxt), jnp.asarray(prob), jnp.asarray(reward), jnp.asarray(mdp.noise),
                  jnp.asarray(mdp.gamma), jnp.asarray(start))


def pad_policy(policy: np.ndarray | Array) -> Array:
    """Append a uniform row for the terminal state to an ``(S, A)`` policy."""
    A = policy.shape[1]
    return jnp.concatenate([jnp.asarray(policy), jnp.full((1, A), 1.0 / A)], axis=0)


def _log(p: Array) -> Array:
    return jnp.where(p > 0, jnp.log(jnp.where(p > 0, p, 1.0)), -jnp.inf)


def sample_batch(key: Array, tab: Tables, behavior: Array, n: int = BATCH_EPISODES,
                 horizon: int = 1500) -> dict[str, Array]:
    """Sample ``n`` episodes of at most ``horizon`` steps under ``behavior`` (``(S + 1, A)``).

    Returns:
        Dict with ``states`` ``(n, horizon + 1)`` (S marks terminal and padding),
        ``actions``, ``rewards``, ``discounts`` ``(n, horizon)`` (0 on padding),
        ``mask`` ``(n, horizon)`` and ``lengths`` ``(n,)``.
    """
    S = tab.start.shape[0] - 1
    k0, key = jax.random.split(key)
    x0 = jax.random.categorical(k0, _log(tab.start), shape=(n,)).astype(tab.next_state.dtype)

    def step(carry: tuple[Array, Array], k: Array) -> tuple[tuple[Array, Array], tuple[Array, ...]]:
        x, alive = carry
        ka, ks, kr = jax.random.split(k, 3)
        a = jax.random.categorical(ka, _log(behavior[x]))
        slot = jax.random.categorical(ks, _log(tab.prob[x, a]))
        nxt = tab.next_state[x, a, slot]
        a = a.astype(nxt.dtype)
        r = tab.reward[x, a, slot] + tab.noise * jax.random.normal(kr, (n,))
        done = nxt == S
        disc = jnp.where(done, 0.0, tab.gamma)
        new_x = jnp.where(alive, nxt, S)
        out = (jnp.where(alive, a, 0), jnp.where(alive, r, 0.0), jnp.where(alive, disc, 0.0), alive)
        return (new_x, alive & ~done), (*out, new_x)

    (_, _), (actions, rewards, discounts, mask, nexts) = jax.lax.scan(
        step, (x0, jnp.ones(n, dtype=bool)), jax.random.split(key, horizon))
    states = jnp.concatenate([x0[None, :], nexts], axis=0).T
    return {"states": states, "actions": actions.T, "rewards": rewards.T, "discounts": discounts.T,
            "mask": mask.T, "lengths": mask.sum(axis=0)}


def step_inputs(batch: dict[str, Array], Q: Array, pi: Array, mu: Array) -> dict[str, Array]:
    """Step inputs of a batch with Q frozen.

    Args:
        batch: ``sample_batch`` output.
        Q: ``(S + 1, A)`` table whose last row (terminal) is 0.
        pi, mu: ``(S + 1, A)`` policies.

    Returns:
        Dict with the ``FIELDS`` arrays ``(n, H)``, ``v_end``, ``u_end``, ``m_end``
        ``(n,)`` and ``mask``; fields are 0 on padding.
    """
    mask = batch["mask"]
    H = mask.shape[1]
    x = batch["states"][:, :H]
    a = batch["actions"]
    Qx = Q[x]
    take = lambda arr: jnp.take_along_axis(arr, a[..., None], axis=2)[..., 0]  # noqa: E731
    zero = lambda arr: jnp.where(mask, arr, 0.0)  # noqa: E731
    out = {"r": zero(batch["rewards"]), "g": zero(batch["discounts"]), "pi": zero(take(pi[x])),
           "mu": zero(take(mu[x])), "q": zero(take(Qx)), "v": zero((pi[x] * Qx).sum(-1)),
           "u": zero((mu[x] * Qx).sum(-1)), "m": zero(Qx.max(-1))}
    last = jnp.take_along_axis(batch["states"], batch["lengths"][:, None], axis=1)[:, 0]
    S = Q.shape[0] - 1
    alive = last != S
    Qe = Q[last]
    out["v_end"] = jnp.where(alive, (pi[last] * Qe).sum(-1), 0.0)
    out["u_end"] = jnp.where(alive, (mu[last] * Qe).sum(-1), 0.0)
    out["m_end"] = jnp.where(alive, Qe.max(-1), 0.0)
    out["mask"] = mask
    return out


def _jop(name: str, args: list[Array]) -> Array:
    if name == "add":
        return args[0] + args[1]
    if name == "sub":
        return args[0] - args[1]
    if name == "mul":
        return args[0] * args[1]
    if name == "div":
        safe = jnp.abs(args[1]) >= TINY
        return jnp.where(safe, args[0] / jnp.where(safe, args[1], 1.0), 0.0)
    if name == "neg":
        return -args[0]
    if name == "min":
        return jnp.minimum(args[0], args[1])
    if name == "max":
        return jnp.maximum(args[0], args[1])
    if name == "clip":
        return jnp.minimum(jnp.maximum(args[0], args[1]), args[2])
    if name == "abs":
        return jnp.abs(args[0])
    if name == "exp":
        return jnp.exp(jnp.minimum(args[0], EXP_CAP))
    if name == "log":
        return jnp.log(jnp.maximum(jnp.abs(args[0]), TINY))
    if name == "sqrt":
        return jnp.sqrt(jnp.abs(args[0]))
    raise ValueError(name)


def evaluate(node: Expr, env: dict[str, Array]) -> Array:
    """Evaluate an expression tree with jax.numpy (same protected semantics as ``rulelab.symbolic``)."""
    if isinstance(node, Const):
        return jnp.asarray(node.value)
    if isinstance(node, Var):
        return env[node.name]
    assert isinstance(node, Op)
    return _jop(node.name, [evaluate(a, env) for a in node.args])


def compile_rule(rule: Rule) -> Callable[[dict[str, Array]], tuple[Array, Array]]:
    """A jit-able function computing ``rule``'s ``(G, w)`` from a ``step_inputs`` dict."""
    K = rule.num_carries

    def targets(inp: dict[str, Array]) -> tuple[Array, Array]:
        mask = inp["mask"]
        n, H = mask.shape
        lengths = mask.sum(axis=1)
        boot = {b: inp[f"{b}_end"] for b in BOOTSTRAP}
        init = jnp.stack([jnp.broadcast_to(evaluate(e, boot), (n,)) for e in rule.init]) if K else jnp.zeros((0, n))

        def back(carry: Array, t: Array) -> tuple[Array, tuple[Array, Array]]:
            carry = jnp.where((t + 1 >= lengths)[None, :], init, carry)
            env = {f: inp[f][:, t] for f in FIELDS}
            env.update({f"c{k}": carry[k] for k in range(K)})
            G = jnp.broadcast_to(evaluate(rule.target, env), (n,))
            w = jnp.broadcast_to(evaluate(rule.weight, env), (n,))
            new = jnp.stack([jnp.broadcast_to(evaluate(e, env), (n,)) for e in rule.update]) if K else carry
            return new, (G, w)

        _, (G, w) = jax.lax.scan(back, init, jnp.arange(H - 1, -1, -1))
        G, w = G[::-1].T, w[::-1].T
        return jnp.where(mask, G, 0.0), jnp.where(mask, w, 0.0)

    return targets


def update(Q: Array, counts: Array, batch: dict[str, Array], G: Array, w: Array) -> tuple[Array, Array]:
    """The learner's update; returns new ``(Q, counts)``. The terminal row stays 0."""
    S1, A = Q.shape
    mask = batch["mask"]
    H = mask.shape[1]
    flat = (batch["states"][:, :H] * A + batch["actions"]).reshape(-1)
    wm = jnp.where(mask, w, 0.0).reshape(-1)
    W = jnp.zeros(S1 * A).at[flat].add(wm)
    WG = jnp.zeros(S1 * A).at[flat].add(wm * jnp.where(mask, G, 0.0).reshape(-1))
    hit = W > 0
    c = counts.reshape(-1)
    alpha = (1.0 + c) ** (-STEP_EXPONENT)
    q = Q.reshape(-1)
    q = jnp.where(hit, q + alpha * (WG / jnp.where(hit, W, 1.0) - q), q)
    c = c + hit.astype(c.dtype)
    Q, counts = q.reshape(S1, A), c.reshape(S1, A)
    return Q.at[S1 - 1].set(0.0), counts


def greedy(Q: Array) -> Array:
    """Greedy policy with ties split evenly."""
    best = (Q == Q.max(axis=1, keepdims=True)).astype(Q.dtype)
    return best / best.sum(axis=1, keepdims=True)


RuleFn = Callable[[Any, dict[str, Array]], tuple[Array, Array]]


def lifetime(key: Array, tab: Tables, target: Array, base: Array, epsilon: float | Array, rule_fn: RuleFn,
             params: Any, truth_q: Array, truth_d: Array, *, num_batches: int, horizon: int,
             step_budget: int | Array | None = None, control: bool = False) -> dict[str, Array]:
    """Run one learner lifetime of ``num_batches`` batches of ``BATCH_EPISODES`` episodes.

    Batches after the step budget is reached leave Q unchanged, so a lifetime
    with a large ``num_batches`` behaves like the NumPy learner's budgeted run.

    Args:
        key: PRNG key.
        tab: ``tables(mdp)``.
        target: ``(S + 1, A)`` target policy (evaluation; ignored in control).
        base: ``(S + 1, A)`` exploration distribution.
        epsilon: Exploration weight.
        rule_fn: ``rule_fn(params, inputs) -> (G, w)``.
        params: Rule parameters (any pytree).
        truth_q: ``(S + 1, A)`` Q^pi (or Q*), terminal row 0.
        truth_d: ``(S + 1, A)`` d_mu, terminal row 0.
        num_batches: Static number of batches.
        horizon: Static episode cap (the MDP's horizon).
        step_budget: Environment-step budget; ``None`` for no budget.
        control: Static flag; greedy target policy when True.

    Returns:
        Dict with ``error`` ``(num_batches + 1,)`` relative errors, ``steps``
        ``(num_batches + 1,)`` cumulative steps, ``area`` (as in
        ``rulelab.learner``), and the final ``q``.
    """
    S1, A = truth_q.shape
    norm = jnp.sqrt((truth_d * truth_q**2).sum())
    rel = lambda Q: jnp.sqrt((truth_d * (Q - truth_q) ** 2).sum()) / jnp.maximum(norm, 1e-12)  # noqa: E731
    budget = jnp.inf if step_budget is None else step_budget

    def one(state: tuple[Array, Array, Array], k: Array) -> tuple[tuple[Array, Array, Array], tuple[Array, Array]]:
        Q, counts, total = state
        pi = greedy(Q) if control else target
        mu = (1.0 - epsilon) * pi + epsilon * base
        batch = sample_batch(k, tab, mu, BATCH_EPISODES, horizon)
        inp = step_inputs(batch, Q, pi, mu)
        G, w = rule_fn(params, inp)
        newQ, newC = update(Q, counts, batch, G, w)
        active = total < budget
        Q = jnp.where(active, newQ, Q)
        counts = jnp.where(active, newC, counts)
        total = total + jnp.where(active, batch["lengths"].sum(), 0)
        return (Q, counts, total), (rel(Q), total)

    Q0 = jnp.zeros((S1, A))
    init = (Q0, jnp.zeros((S1, A), dtype=jnp.int32), jnp.asarray(0))
    (Q, _, _), (errs, steps) = jax.lax.scan(one, init, jax.random.split(key, num_batches))
    error = jnp.concatenate([rel(Q0)[None], errs])
    steps = jnp.concatenate([jnp.zeros(1, dtype=steps.dtype), steps])
    widths = jnp.diff(steps).astype(error.dtype)
    area = (error[:-1] * widths).sum() / jnp.maximum(steps[-1], 1)
    return {"error": error, "steps": steps, "area": area, "q": Q}
