"""The fixed replay learner for tabular instances.

Eight actors step the MDP in lockstep and append transitions to one circular
buffer each. Every iteration, each actor takes 32 steps; then the learner
samples 8 windows of 256 transitions (uniform over actors and over start
positions whose window is fully written), lets the operator observe the batch,
computes its targets, and moves every visited Q(x_i, a_i) a step of 0.3 toward
the mean target it received in that batch. Q starts at 0.

In evaluation mode the target policy is the instance's fixed π and actors
follow (1 − ε) π + ε explore. In control mode the target is greedy with
respect to the current Q (ties split evenly) and actors follow
(1 − ε) greedy(Q) + ε explore. Several seeds run in parallel: every array has
a leading seed axis, and the operator is called on all seeds at once.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, NamedTuple

import jax
import jax.numpy as jnp
import numpy as np

from credit_lab.seeding import SeededOperator, seed_keys, seeded
from credit_lab.tabular import exact
from credit_lab.tabular.mdp import TabularInstance
from credit_lab.types import Batch, MakeOperator


@dataclass(frozen=True)
class LearnerConfig:
    """Fixed learner settings. Every run uses ``LEARNER``."""

    actors: int = 8
    steps_per_iteration: int = 32
    windows: int = 8
    window_length: int = 256
    buffer_per_actor: int = 4096
    step_size: float = 0.3
    max_episode_steps: int = 20_000


LEARNER = LearnerConfig()


class _Tables(NamedTuple):
    next_states: jax.Array
    next_probs: jax.Array
    rewards: jax.Array
    terminal: jax.Array
    initial: jax.Array
    target: jax.Array
    explore: jax.Array


class _Buffer(NamedTuple):
    states: jax.Array  # (N, actors, cap) int32
    actions: jax.Array
    rewards: jax.Array
    terminal: jax.Array
    behavior: jax.Array  # (N, actors, cap, A)
    count: jax.Array  # scalar int32, transitions written per actor


class _Actors(NamedTuple):
    state: jax.Array  # (N, actors)
    steps: jax.Array


class RunResult(NamedTuple):
    """Q-tables recorded during a run.

    Attributes:
        q: ``(seeds, checkpoints, S, A)`` float64 Q-tables after each checkpoint.
        steps: ``(checkpoints,)`` environment steps (all actors) at each checkpoint.
    """

    q: np.ndarray
    steps: np.ndarray


def greedy_probs(q: jax.Array) -> jax.Array:
    """Greedy policy over the last axis with ties split evenly."""
    best = q >= jnp.max(q, axis=-1, keepdims=True)
    return best / jnp.sum(best, axis=-1, keepdims=True)


def _tables(instance: TabularInstance) -> _Tables:
    mdp = instance.mdp
    target = instance.target if instance.target is not None else np.zeros_like(instance.explore)
    return _Tables(*(jnp.asarray(x) for x in (mdp.next_states, mdp.next_probs, mdp.rewards, mdp.terminal,
                                               mdp.initial, target, instance.explore)))


def _policies(tables: _Tables, q: jax.Array, control: bool, epsilon: float) -> tuple[jax.Array, jax.Array]:
    """Target and behavior policies ``(S, A)`` for one seed's Q-table."""
    target = greedy_probs(q) if control else tables.target
    return target, (1.0 - epsilon) * target + epsilon * tables.explore


def _act(tables: _Tables, behavior: jax.Array, actors: _Actors, key: jax.Array, noise: float,
         max_steps: int) -> tuple[_Actors, tuple[jax.Array, ...]]:
    """One synchronous step of every actor of one seed."""
    k_a, k_s, k_r, k_0 = jax.random.split(key, 4)
    x = actors.state
    mu = behavior[x]
    a = jax.random.categorical(k_a, jnp.log(mu))
    probs = tables.next_probs[x, a]
    j = jax.random.categorical(k_s, jnp.log(probs))
    nxt = tables.next_states[x, a, j]
    r = tables.rewards[x, a, j] + noise * jax.random.normal(k_r, x.shape, dtype=jnp.float64)
    done = tables.terminal[x, a, j] | (actors.steps + 1 >= max_steps)
    fresh = jax.random.categorical(k_0, jnp.log(tables.initial), shape=x.shape)
    new = _Actors(jnp.where(done, fresh, nxt).astype(jnp.int32), jnp.where(done, 0, actors.steps + 1))
    return new, (x, a.astype(jnp.int32), r, done, mu)


def _window(buffer: _Buffer, actor: jax.Array, start: jax.Array, T: int) -> tuple[jax.Array, ...]:
    """One window of one seed's buffer: states (T+1), actions, rewards, terminal (T), behavior (T+1, A)."""
    cap = buffer.states.shape[-1]
    idx = (start + jnp.arange(T + 1)) % cap
    return (buffer.states[actor, idx], buffer.actions[actor, idx[:-1]], buffer.rewards[actor, idx[:-1]],
            buffer.terminal[actor, idx[:-1]], buffer.behavior[actor, idx])


def make_batch(states: jax.Array, actions: jax.Array, rewards: jax.Array, terminal: jax.Array,
               behavior: jax.Array, q: jax.Array, target: jax.Array, gamma: float) -> Batch:
    """Build one seed's ``Batch`` from windows of state indices.

    Args:
        states: ``(B, T+1)`` int states.
        actions: ``(B, T)`` int actions.
        rewards: ``(B, T)`` rewards.
        terminal: ``(B, T)`` bool, True where the transition ended an episode.
        behavior: ``(B, T+1, A)`` recorded behavior probabilities.
        q: ``(S, A)`` current Q-table.
        target: ``(S, A)`` target policy.
        gamma: Discount.

    Returns:
        The float64 batch, with one-hot observations and features and
        everything after the first terminal transition marked as padding.
    """
    S = q.shape[0]
    ended_before = jnp.cumsum(terminal, axis=1) - terminal
    mask = ended_before == 0
    discounts = jnp.where(mask & ~terminal, gamma, 0.0)
    onehot = jax.nn.one_hot(states, S, dtype=jnp.float64)
    return Batch(observations=onehot, features=onehot, q_values=q[states], target_probs=target[states],
                 behavior_probs=behavior, actions=actions, rewards=jnp.where(mask, rewards, 0.0),
                 discounts=discounts, mask=mask)


def _update(q: jax.Array, batch: Batch, states: jax.Array, g: jax.Array, step_size: float) -> jax.Array:
    """Move each visited Q(x, a) toward the mean of its targets in the batch."""
    S, A = q.shape
    cell = (states[:, :-1] * A + batch.actions).reshape(-1)
    valid = batch.mask.reshape(-1)
    g = jnp.where(jnp.isfinite(g), g, jnp.nan).reshape(-1)
    error = jnp.where(valid, g - q.reshape(-1)[cell], 0.0)
    total = jax.ops.segment_sum(error, cell, num_segments=S * A)
    count = jax.ops.segment_sum(valid.astype(q.dtype), cell, num_segments=S * A)
    return q + step_size * (total / jnp.maximum(count, 1.0)).reshape(S, A)


def _where_tree(flag: jax.Array, new: Any, old: Any) -> Any:
    return jax.tree.map(lambda a, b: jnp.where(flag, a, b), new, old)


def run_seeded(instance: TabularInstance, operator: SeededOperator, keys: jax.Array, total_steps: int,
               checkpoints: int = 20, config: LearnerConfig = LEARNER) -> RunResult:
    """Run the learner on several seeds at once with a seed-batched operator.

    Args:
        instance: The tabular instance.
        operator: Seed-batched operator functions.
        keys: ``(N, 2)`` uint32 keys, one per seed.
        total_steps: Environment steps per seed, over all actors; rounded up to
            whole iterations per checkpoint.
        checkpoints: Number of times the Q-table is recorded, evenly spaced.
        config: Learner settings; leave at ``LEARNER``.

    Returns:
        The recorded Q-tables and step counts.
    """
    tables = _tables(instance)
    S, A = instance.mdp.num_states, instance.mdp.num_actions
    N, M, T = keys.shape[0], config.actors, config.window_length
    cap, B = config.buffer_per_actor, config.windows
    per_iteration = M * config.steps_per_iteration
    inner = max(1, -(-total_steps // (checkpoints * per_iteration)))
    control, eps, gamma = instance.mode == "control", instance.epsilon, instance.gamma
    noise, max_steps = instance.mdp.reward_noise, config.max_episode_steps

    def seed_step(q: jax.Array, actors: _Actors, key: jax.Array):
        _, behavior = _policies(tables, q, control, eps)
        return _act(tables, behavior, actors, key, noise, max_steps)

    def collect(q, actors, buffer, key):
        def body(carry, k):
            actors, buffer = carry
            actors, (x, a, r, d, mu) = jax.vmap(seed_step)(q, actors, jax.random.split(k, N))
            slot = buffer.count % cap
            buffer = _Buffer(buffer.states.at[:, :, slot].set(x), buffer.actions.at[:, :, slot].set(a),
                             buffer.rewards.at[:, :, slot].set(r), buffer.terminal.at[:, :, slot].set(d),
                             buffer.behavior.at[:, :, slot].set(mu), buffer.count + 1)
            return (actors, buffer), None

        (actors, buffer), _ = jax.lax.scan(body, (actors, buffer), jax.random.split(key, config.steps_per_iteration))
        return actors, buffer

    def sample(q, buffer, key):
        k_a, k_s = jax.random.split(key)
        actor = jax.random.randint(k_a, (N, B), 0, M)
        oldest = jnp.maximum(buffer.count - cap, 0)
        newest = buffer.count - 1 - T  # last start whose window is fully written
        start = jax.random.randint(k_s, (N, B), oldest, jnp.maximum(newest, oldest) + 1)

        def one_seed(buf, act, st, q_s):
            target, _ = _policies(tables, q_s, control, eps)
            w = jax.vmap(lambda a_, s_: _window(buf, a_, s_, T))(act, st)
            return w[0], make_batch(*w, q=q_s, target=target, gamma=gamma)

        axes = (_Buffer(0, 0, 0, 0, 0, None), 0, 0, 0)
        return jax.vmap(one_seed, in_axes=axes)(buffer, actor, start, q)

    def iteration(carry, key):
        q, actors, buffer, aux = carry
        k_c, k_s, k_o = jax.random.split(key, 3)
        actors, buffer = collect(q, actors, buffer, k_c)
        states, batch = sample(q, buffer, k_s)
        ready = buffer.count >= T + 1
        new_aux = operator.observe(aux, batch, jax.random.split(k_o, N))
        g = operator.targets(new_aux, batch)
        new_q = jax.vmap(lambda q_s, b, st, g_s: _update(q_s, b, st, g_s, config.step_size))(q, batch, states, g)
        return (jnp.where(ready, new_q, q), actors, buffer, _where_tree(ready, new_aux, aux)), None

    def checkpoint(carry, keys_c):
        carry, _ = jax.lax.scan(iteration, carry, keys_c)
        return carry, carry[0]

    @jax.jit
    def run(keys: jax.Array):
        k_env, k_op, k_loop = jnp.moveaxis(jax.vmap(lambda k: jax.random.split(k, 3))(keys), 1, 0)
        start = jax.vmap(lambda k: jax.random.categorical(k, jnp.log(tables.initial), shape=(M,)))(k_env)
        actors = _Actors(start.astype(jnp.int32), jnp.zeros((N, M), jnp.int32))
        buffer = _Buffer(jnp.zeros((N, M, cap), jnp.int32), jnp.zeros((N, M, cap), jnp.int32),
                         jnp.zeros((N, M, cap)), jnp.zeros((N, M, cap), bool), jnp.zeros((N, M, cap, A)),
                         jnp.zeros((), jnp.int32))
        aux = operator.init(k_op)
        loop_keys = jax.random.split(k_loop[0], checkpoints * inner).reshape(checkpoints, inner, 2)
        carry = (jnp.zeros((N, S, A)), actors, buffer, aux)
        _, qs = jax.lax.scan(checkpoint, carry, loop_keys)
        return qs

    qs = np.asarray(run(keys))
    steps = (np.arange(1, checkpoints + 1) * inner * per_iteration).astype(np.int64)
    return RunResult(q=np.moveaxis(qs, 0, 1), steps=steps)


def run(instance: TabularInstance, make_operator: MakeOperator, seeds: list[int], total_steps: int,
        checkpoints: int = 20) -> RunResult:
    """Run the learner with an operator factory on the given seeds.

    Example: ``run(instance, make_reference("retrace", 0.9), seeds=[0, 1], total_steps=100_000)``.
    """
    return run_seeded(instance, seeded(make_operator(instance.spec)), seed_keys(seeds), total_steps, checkpoints)


def evaluation_errors(instance: TabularInstance, result: RunResult) -> np.ndarray:
    """Relative error at the decision states, ``(seeds, checkpoints)``.

    Error = mean over decision states and actions of |Q − Q^π|, divided by the
    largest |Q^π| among those pairs (at least 1e-8).

    Raises:
        ValueError: The instance is a control instance.
    """
    if instance.target is None:
        raise ValueError("evaluation errors need an evaluation instance")
    q_pi = exact.q_values(instance.mdp, instance.gamma, instance.target)[instance.decision_states]
    scale = max(float(np.abs(q_pi).max()), 1e-8)
    gap = np.abs(result.q[:, :, instance.decision_states, :] - q_pi[None, None])
    return gap.mean(axis=(-1, -2)) / scale


def control_returns(instance: TabularInstance, result: RunResult) -> np.ndarray:
    """Normalized start value of the greedy policy, ``(seeds, checkpoints)``: uniform 0, optimal 1."""
    mdp, gamma = instance.mdp, instance.gamma
    uniform = np.full((mdp.num_states, mdp.num_actions), 1.0 / mdp.num_actions)
    low = exact.start_value(mdp, gamma, uniform)
    high = exact.start_value(mdp, gamma, exact.greedy(exact.optimal_q(mdp, gamma)))
    out = np.empty(result.q.shape[:2])
    for s in range(out.shape[0]):
        for c in range(out.shape[1]):
            value = exact.start_value(mdp, gamma, exact.greedy(result.q[s, c]))
            out[s, c] = (value - low) / (high - low) if not np.isclose(high, low) else np.nan
    return out
