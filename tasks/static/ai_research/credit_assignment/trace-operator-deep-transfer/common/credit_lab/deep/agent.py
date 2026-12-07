"""The fixed replay-based deep Q-learning agent.

Each seed runs ``actors`` copies of the environment in lockstep. Actor i
follows ε_i-greedy with ε_i = 0.4^(1 + 7 i / (actors − 1)) with respect to
the online network and records μ(· | x_t) with every action. Transitions go
to one circular buffer per actor, so whole episodes are stored in order.

After every ``steps_per_update`` steps of all actors, once ``learning_starts``
environment steps have been taken, the agent samples ``windows`` windows of
``window_length`` transitions (uniform over actors and fully written start
positions). It builds a :class:`Batch` whose ``features`` and ``q_values``
come from the target network and whose ``target_probs`` are greedy with
respect to the online network (ties to the lowest action), calls
``observe`` and then ``targets``, and takes one Adam step on the Huber loss
between the online Q(x_i, a_i) and the targets, averaged over real
transitions. Targets are constants. The target network copies the online
network every ``target_period`` updates.

Several seeds train in parallel; every array carries a leading seed axis and
the operator is called on all seeds at once. Episode returns (the sum of the
rewards paid during an episode) are binned by the environment step at which
the episode ended.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, replace
from typing import Any, NamedTuple

import jax
import jax.numpy as jnp
import numpy as np

from credit_lab.deep import network
from credit_lab.deep.envs import Env
from credit_lab.seeding import SeededOperator, seed_keys, seeded
from credit_lab.types import Batch, EnvSpec, MakeOperator


@dataclass(frozen=True)
class AgentConfig:
    """Agent settings. ``AGENT`` is the fixed configuration of every 2-million-step run.

    ``scaled(total_steps)`` gives a shorter run for smoke tests; it shrinks
    the replay buffer and warm-up in proportion and keeps every other setting.
    """

    actors: int = 8
    total_steps: int = 2_000_000
    replay_per_actor: int = 12_500
    windows: int = 16
    window_length: int = 100
    steps_per_update: int = 25
    learning_starts: int = 20_000
    target_period: int = 50
    learning_rate: float = 3e-4
    adam_eps: float = 1e-5
    max_grad_norm: float = 10.0
    width: int = 128
    gamma: float = 0.99
    curve_bins: int = 50
    chunk_updates: int = 250

    def scaled(self, total_steps: int) -> AgentConfig:
        """A shorter run with the buffer and warm-up shrunk by the same factor (with floors)."""
        f = total_steps / self.total_steps
        return replace(self, total_steps=int(total_steps),
                       replay_per_actor=max(int(self.replay_per_actor * f), 4 * self.window_length),
                       learning_starts=max(int(self.learning_starts * f), self.actors * (self.window_length + 1)))

    @property
    def updates(self) -> int:
        """Number of update cycles in a run."""
        return max(1, self.total_steps // (self.actors * self.steps_per_update))


AGENT = AgentConfig()


class RunResult(NamedTuple):
    """Outcome of one agent run.

    Attributes:
        return_sum: ``(seeds, bins)`` summed returns of episodes that ended in each bin.
        episodes: ``(seeds, bins)`` number of episodes that ended in each bin.
        bin_steps: ``(bins,)`` environment step at the end of each bin.
        seconds: Wall time of the run after the first chunk compiled.
        compile_seconds: Wall time of the first chunk (compilation plus its work).
        params: Final online network weights, leading seed axis.
    """

    return_sum: np.ndarray
    episodes: np.ndarray
    bin_steps: np.ndarray
    seconds: float
    compile_seconds: float
    params: Any

    def curve(self) -> np.ndarray:
        """``(seeds, bins)`` mean episode return per bin; NaN where no episode ended."""
        with np.errstate(invalid="ignore", divide="ignore"):
            return np.where(self.episodes > 0, self.return_sum / np.maximum(self.episodes, 1), np.nan)

    def final_return(self, fraction: float = 0.1) -> np.ndarray:
        """``(seeds,)`` mean return of episodes that ended in the last ``fraction`` of the run."""
        k = max(1, int(round(self.episodes.shape[1] * fraction)))
        total, count = self.return_sum[:, -k:].sum(1), self.episodes[:, -k:].sum(1)
        with np.errstate(invalid="ignore", divide="ignore"):
            return np.where(count > 0, total / np.maximum(count, 1), np.nan)


def env_spec(env: Env, config: AgentConfig = AGENT) -> EnvSpec:
    """The ``EnvSpec`` an operator sees for a deep environment."""
    return EnvSpec(num_actions=env.num_actions, obs_shape=tuple(env.obs_shape), feature_dim=config.width,
                   gamma=config.gamma)


class _Adam(NamedTuple):
    m: Any
    v: Any
    t: jax.Array


class _Replay(NamedTuple):
    obs: jax.Array  # (actors, cap, 10, 10, C) bool
    actions: jax.Array
    rewards: jax.Array
    done: jax.Array
    behavior: jax.Array  # (actors, cap, A)
    count: jax.Array


class _State(NamedTuple):
    params: Any
    target: Any
    adam: _Adam
    env: Any
    obs: jax.Array
    running: jax.Array
    replay: _Replay
    aux: Any
    updates: jax.Array
    return_sum: jax.Array
    episodes: jax.Array


def epsilons(actors: int) -> jax.Array:
    """Per-actor exploration rates ε_i = 0.4^(1 + 7 i / (actors − 1))."""
    i = jnp.arange(actors, dtype=jnp.float32)
    return (0.4 ** (1.0 + 7.0 * i / max(actors - 1, 1))).astype(jnp.float32)


def make_batch(obs: jax.Array, actions: jax.Array, rewards: jax.Array, done: jax.Array, behavior: jax.Array,
               params: Any, target: Any, gamma: float) -> Batch:
    """Build one seed's float32 batch from stored windows (see the module docstring)."""
    q_target, features = network.apply(target, obs)
    q_online, _ = network.apply(params, obs)
    greedy = jax.nn.one_hot(jnp.argmax(q_online, axis=-1), q_online.shape[-1], dtype=jnp.float32)
    ended_before = jnp.cumsum(done, axis=1) - done
    mask = ended_before == 0
    discounts = jnp.where(mask & ~done, gamma, 0.0).astype(jnp.float32)
    return Batch(observations=obs.astype(jnp.float32), features=jax.lax.stop_gradient(features),
                 q_values=jax.lax.stop_gradient(q_target), target_probs=greedy, behavior_probs=behavior,
                 actions=actions, rewards=jnp.where(mask, rewards, 0.0).astype(jnp.float32), discounts=discounts,
                 mask=mask)


def _loss(params: Any, obs: jax.Array, actions: jax.Array, g: jax.Array, mask: jax.Array) -> jax.Array:
    q, _ = network.apply(params, obs[:, :-1])
    q_a = jnp.take_along_axis(q, actions[..., None], axis=-1)[..., 0]
    err = q_a - jax.lax.stop_gradient(g)
    huber = jnp.where(jnp.abs(err) <= 1.0, 0.5 * err ** 2, jnp.abs(err) - 0.5)
    return jnp.sum(jnp.where(mask, huber, 0.0)) / jnp.maximum(mask.sum(), 1)


def _adam_step(params: Any, grads: Any, adam: _Adam, config: AgentConfig) -> tuple[Any, _Adam]:
    norm = jnp.sqrt(sum(jnp.sum(g ** 2) for g in jax.tree.leaves(grads)))
    scale = jnp.minimum(1.0, config.max_grad_norm / jnp.maximum(norm, 1e-12))
    grads = jax.tree.map(lambda g: g * scale, grads)
    t = adam.t + 1
    m = jax.tree.map(lambda m_, g: 0.9 * m_ + 0.1 * g, adam.m, grads)
    v = jax.tree.map(lambda v_, g: 0.999 * v_ + 0.001 * g ** 2, adam.v, grads)
    tf = t.astype(jnp.float32)
    lr = (config.learning_rate * jnp.sqrt(1 - 0.999 ** tf) / (1 - 0.9 ** tf)).astype(jnp.float32)
    new = jax.tree.map(lambda p, m_, v_: p - lr * m_ / (jnp.sqrt(v_) + config.adam_eps), params, m, v)
    return new, _Adam(m, v, t)


def train_seeded(env: Env, operator: SeededOperator, keys: jax.Array, config: AgentConfig = AGENT) -> RunResult:
    """Train the agent on several seeds at once with a seed-batched operator.

    Args:
        env: The environment instance.
        operator: Seed-batched operator functions.
        keys: ``(N, 2)`` uint32 keys, one per seed. They fix environment
            seeds, network initialization, and exploration.
        config: Agent settings; ``AGENT`` for a full run.

    Returns:
        Binned episode returns, timings, and the final weights.
    """
    N, M, T, B, A = keys.shape[0], config.actors, config.window_length, config.windows, env.num_actions
    cap, gamma = config.replay_per_actor, config.gamma
    eps = epsilons(M)
    bins, per_cycle = config.curve_bins, M * config.steps_per_update
    cycles = config.updates
    obs_shape = tuple(env.obs_shape)

    def init_seed(key: jax.Array) -> tuple[Any, ...]:
        k_net, k_env = jax.random.split(key)
        params = network.init(k_net, obs_shape[-1], A, config.width)
        env_state = jax.vmap(env.reset)(jax.random.split(k_env, M))
        obs = jax.vmap(env.render)(env_state)
        zeros = jax.tree.map(jnp.zeros_like, params)
        replay = _Replay(jnp.zeros((M, cap, *obs_shape), bool), jnp.zeros((M, cap), jnp.int32),
                         jnp.zeros((M, cap), jnp.float32), jnp.zeros((M, cap), bool),
                         jnp.zeros((M, cap, A), jnp.float32), jnp.zeros((), jnp.int32))
        return params, params, _Adam(zeros, zeros, jnp.zeros((), jnp.int32)), env_state, obs, \
            jnp.zeros(M, jnp.float32), replay

    def act(params: Any, env_state: Any, obs: jax.Array, running: jax.Array, key: jax.Array):
        k_a, k_s, k_r = jax.random.split(key, 3)
        q, _ = network.apply(params, obs)
        greedy = jax.nn.one_hot(jnp.argmax(q, -1), A, dtype=jnp.float32)
        mu = (1 - eps[:, None]) * greedy + eps[:, None] / A
        a = jax.random.categorical(k_a, jnp.log(mu)).astype(jnp.int32)
        nxt, r, done = jax.vmap(env.step)(env_state, a, jax.random.split(k_s, M))
        fresh = jax.vmap(env.reset)(jax.random.split(k_r, M))
        nxt = jax.tree.map(lambda f, n: jnp.where(done.reshape((-1,) + (1,) * (n.ndim - 1)), f, n), fresh, nxt)
        total = running + r
        return nxt, jax.vmap(env.render)(nxt), jnp.where(done, 0.0, total), (obs, a, r, done, mu), \
            jnp.where(done, total, 0.0), done

    def sample(replay: _Replay, key: jax.Array):
        k_a, k_s = jax.random.split(key)
        actor = jax.random.randint(k_a, (B,), 0, M)
        oldest = jnp.maximum(replay.count - cap, 0)
        newest = replay.count - 1 - T
        start = jax.random.randint(k_s, (B,), oldest, jnp.maximum(newest, oldest) + 1)
        idx = (start[:, None] + jnp.arange(T + 1)[None, :]) % cap
        a_idx = actor[:, None]
        return (replay.obs[a_idx, idx], replay.actions[a_idx, idx[:, :-1]], replay.rewards[a_idx, idx[:, :-1]],
                replay.done[a_idx, idx[:, :-1]], replay.behavior[a_idx, idx])

    def cycle(state: _State, inputs: tuple[jax.Array, jax.Array]) -> tuple[_State, None]:
        key, cycle_index = inputs
        k_act, k_sample, k_obs = jax.random.split(key, 3)

        def one_step(carry, k):
            env_state, obs, running, replay, rsum, eps_count, step = carry
            env_state, obs, running, (o, a, r, d, mu), finished, done = jax.vmap(act)(
                carry_params, env_state, obs, running, jax.random.split(k, N))
            slot = replay.count % cap
            replay = _Replay(replay.obs.at[:, :, slot].set(o), replay.actions.at[:, :, slot].set(a),
                             replay.rewards.at[:, :, slot].set(r), replay.done.at[:, :, slot].set(d),
                             replay.behavior.at[:, :, slot].set(mu), replay.count + 1)
            b = jnp.minimum((step * M * bins) // config.total_steps, bins - 1)
            rsum = rsum.at[:, b].add(finished.sum(-1))
            eps_count = eps_count.at[:, b].add(done.sum(-1).astype(jnp.int32))
            return (env_state, obs, running, replay, rsum, eps_count, step + 1), None

        carry_params = state.params
        steps_done = cycle_index * config.steps_per_update
        carry = (state.env, state.obs, state.running, state.replay, state.return_sum, state.episodes, steps_done)
        carry, _ = jax.lax.scan(one_step, carry, jax.random.split(k_act, config.steps_per_update))
        env_state, obs, running, replay, rsum, eps_count, _ = carry
        windows = jax.vmap(sample, in_axes=(_Replay(0, 0, 0, 0, 0, None), 0))(replay, jax.random.split(k_sample, N))
        batch = jax.vmap(lambda *w: make_batch(*w[:5], w[5], w[6], gamma))(*windows, state.params, state.target)
        ready = (replay.count * M >= config.learning_starts) & (replay.count >= T + 1)
        aux = operator.observe(state.aux, batch, jax.random.split(k_obs, N))
        g = operator.targets(aux, batch)
        grads = jax.vmap(jax.grad(_loss))(state.params, batch.observations, batch.actions,
                                          g.astype(jnp.float32), batch.mask)
        params, adam = jax.vmap(lambda p, gr, ad: _adam_step(p, gr, ad, config))(state.params, grads, state.adam)
        keep = lambda new, old: jax.tree.map(lambda n, o: jnp.where(ready, n, o), new, old)  # noqa: E731
        params, adam, aux = keep(params, state.params), keep(adam, state.adam), keep(aux, state.aux)
        updates = state.updates + ready.astype(jnp.int32)
        sync = ready & (updates % config.target_period == 0)
        target = jax.tree.map(lambda p, t: jnp.where(sync, p, t), params, state.target)
        return _State(params, target, adam, env_state, obs, running, replay, aux, updates, rsum, eps_count), None

    @jax.jit
    def start(keys: jax.Array) -> _State:
        k_seed, k_op = jnp.moveaxis(jax.vmap(lambda k: jax.random.split(k, 2))(keys), 1, 0)
        params, target, adam, env_state, obs, running, replay = jax.vmap(init_seed)(k_seed)
        replay = replay._replace(count=jnp.zeros((), jnp.int32))
        return _State(params, target, adam, env_state, obs, running, replay, operator.init(k_op),
                      jnp.zeros((), jnp.int32), jnp.zeros((N, bins), jnp.float32), jnp.zeros((N, bins), jnp.int32))

    @jax.jit
    def chunk(state: _State, keys_c: jax.Array, indices: jax.Array) -> _State:
        state, _ = jax.lax.scan(cycle, state, (keys_c, indices))
        return state

    state = start(keys)
    loop_key = jax.random.fold_in(keys[0], 7)
    size = max(d for d in range(1, min(config.chunk_updates, cycles) + 1) if cycles % d == 0)
    compile_seconds, seconds, done_cycles = 0.0, 0.0, 0
    while done_cycles < cycles:
        n = size
        ks = jax.random.split(jax.random.fold_in(loop_key, done_cycles), n)
        tic = time.perf_counter()
        state = chunk(state, ks, jnp.arange(done_cycles, done_cycles + n))
        jax.block_until_ready(state.updates)
        elapsed = time.perf_counter() - tic
        if done_cycles == 0:
            compile_seconds = elapsed
        else:
            seconds += elapsed
        done_cycles += n
    edges = (np.arange(1, bins + 1) * config.total_steps // bins).astype(np.int64)
    return RunResult(np.asarray(state.return_sum, np.float64), np.asarray(state.episodes, np.int64), edges,
                     seconds, compile_seconds, state.params)


def train(env: Env, make_operator: MakeOperator, seeds: list[int], config: AgentConfig = AGENT) -> RunResult:
    """Train with an operator factory on the given seeds.

    Example: ``train(make_env("minatar", "breakout"), make_reference("retrace", 0.95), seeds=[0, 1])``.
    """
    return train_seeded(env, seeded(make_operator(env_spec(env, config))), seed_keys(seeds), config)


def random_returns(env: Env, episodes: int, seed: int = 0, max_steps: int = 20_000) -> np.ndarray:
    """Returns of ``episodes`` episodes of the uniform random policy, run in parallel.

    Episodes longer than ``max_steps`` are cut and counted with the reward they had.
    """

    @jax.jit
    def rollout(key: jax.Array) -> jax.Array:
        k_reset, k_loop = jax.random.split(key)
        state = jax.vmap(env.reset)(jax.random.split(k_reset, episodes))

        def body(carry, k):
            state, total, alive = carry
            k_a, k_s = jax.random.split(k)
            a = jax.random.randint(k_a, (episodes,), 0, env.num_actions)
            state, r, done = jax.vmap(env.step)(state, a, jax.random.split(k_s, episodes))
            total = total + jnp.where(alive, r, 0.0)
            return (state, total, alive & ~done), None

        carry = (state, jnp.zeros(episodes, jnp.float32), jnp.ones(episodes, bool))
        (_, total, _), _ = jax.lax.scan(body, carry, jax.random.split(k_loop, max_steps))
        return total

    return np.asarray(rollout(jax.random.PRNGKey(seed)), np.float64)
