"""The training loop: PPO-RNN from pixels on batches of levels.

One iteration is one outer loop: every environment of the batch is put on a
level, then `outer_loops` inner loops follow, each `num_steps` steps of play
and one PPO update. An episode is capped at the length of an outer loop, and
an environment restarts on its own level whenever an episode ends.

The batch's levels are of one kind per iteration. After a REPLAY batch comes
a GENERATED one: the teacher's `generate` is called on every replayed level.
Otherwise the batch is REPLAY with chance `replay_rate`, once the buffer is
`min_fill` full, and RANDOM (levels of the game's own generator) if not. The
learner trains on every kind. After the outer loop the teacher's `score`
judges the batch: RANDOM and GENERATED levels are offered to the replay
buffer, REPLAY levels have their stored score overwritten.

The teacher's `generate` is traced into `begin` and its `score` into
`finish`, and nowhere else, so each is compiled once per training run.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, NamedTuple

import jax
import jax.numpy as jnp
import optax
from craftax.craftax.craftax_state import EnvParams, EnvState

from craftax_teacher import buffer as buffer_lib
from craftax_teacher import env as env_lib
from craftax_teacher import levels as levels_lib
from craftax_teacher.buffer import Buffer
from craftax_teacher.levels import NUM_ACHIEVEMENTS, STATIC
from craftax_teacher.student import ActorCriticRNN, empty_memory
from craftax_teacher.teacher_api import (
    GENERATED,
    RANDOM,
    REPLAY,
    Context,
    LevelRecord,
    Rollout,
)

Scorer = Callable[[Rollout, EnvState, LevelRecord, Context], jax.Array]
Generator = Callable[[jax.Array, EnvState, LevelRecord, Context], EnvState]
GAE_UNROLL = 16
LOSS_PARTS = ("policy_loss", "value_loss", "entropy", "approx_kl")
KIND_NAMES = ("random", "replay", "generated")


class Config(NamedTuple):
    """Settings of one training run; the defaults are the task's fixed values.

    Attributes:
        num_envs: The batch: vectorised environments per learner.
        num_steps: Steps of one inner loop, followed by one PPO update.
        outer_loops: Inner loops of one outer loop.
        num_iterations: Outer loops of a full run (119 is 998M steps).
        capacity: Levels the replay buffer holds.
        replay_rate: Chance that an iteration replays, once allowed.
        min_fill: Share of the buffer that must be full before any replay.
        staleness: Weight of a level's age in its chance of replay.
        temperature: Temperature of the rank term of that chance.
        lr: Initial Adam learning rate, annealed linearly to zero.
        update_epochs: PPO epochs per update.
        num_minibatches: Minibatches per epoch, split over environments.
        gamma: Discount.
        gae_lambda: GAE lambda.
        clip_eps: PPO clipping range.
        ent_coef: Entropy bonus weight.
        vf_coef: Value loss weight.
        max_grad_norm: Gradient clipping norm.
    """

    num_envs: int = 1024
    num_steps: int = 128
    outer_loops: int = 64
    num_iterations: int = 119
    capacity: int = 4000
    replay_rate: float = 0.5
    min_fill: float = 0.5
    staleness: float = 0.3
    temperature: float = 1.0
    lr: float = 2e-4
    update_epochs: int = 4
    num_minibatches: int = 8
    gamma: float = 0.99
    gae_lambda: float = 0.8
    clip_eps: float = 0.2
    ent_coef: float = 0.01
    vf_coef: float = 0.5
    max_grad_norm: float = 1.0


class Run(NamedTuple):
    """Everything one learner carries between iterations.

    Attributes:
        params: Network weights.
        opt_state: Optimiser state.
        key: Random key.
        iteration: Iterations finished.
        kind: Kind of the current batch.
        buffer: The learner's replay buffer.
        slot: Buffer slot of each environment's level, -1 if not held.
        depth: Calls of `generate` behind each environment's level.
        start: The level each environment plays: its first state.
        state: Each environment's current game state.
        obs: Each environment's current picture, uint8.
        memory: Each environment's GRU memory.
        starts: True where the current picture begins an episode.
        ep_return: Reward collected so far in each running episode.
        ep_length: Steps so far in each running episode.
        best: Highest finished-episode return per environment this outer loop.
        real_return: Mean episode return on the latest RANDOM batch.
    """

    params: Any
    opt_state: Any
    key: jax.Array
    iteration: jax.Array
    kind: jax.Array
    buffer: Buffer
    slot: jax.Array
    depth: jax.Array
    start: EnvState
    state: EnvState
    obs: jax.Array
    memory: jax.Array
    starts: jax.Array
    ep_return: jax.Array
    ep_length: jax.Array
    best: jax.Array
    real_return: jax.Array


class Tally(NamedTuple):
    """Per-environment episode totals of one outer loop, each [envs, ...]."""

    episodes: jax.Array
    return_sum: jax.Array
    length_sum: jax.Array
    achievement_sum: jax.Array


class Transition(NamedTuple):
    """One step of every environment, as PPO stores it."""

    starts: jax.Array
    action: jax.Array
    value: jax.Array
    reward: jax.Array
    done: jax.Array
    log_prob: jax.Array
    obs: jax.Array


class TeacherError(ValueError):
    """One of the teacher's two functions cannot be used."""


class ScoreError(TeacherError):
    """The teacher's score did not run, or returned an unusable value."""


class ScoreValueError(ScoreError):
    """The teacher's score returned NaN or infinity for a level."""


class ScoreRunError(ScoreError):
    """The teacher's score failed to compile, or ran out of memory."""


class GenerateRunError(TeacherError):
    """The teacher's generate failed to compile, or ran out of memory."""


def copy_parents(
    keys: jax.Array, parents: EnvState, record: LevelRecord, ctx: Context
) -> EnvState:
    """Return every parent unchanged: a generator that makes nothing new."""
    return parents


def first_call_inputs(config: Config, learners: int):
    """Return zero inputs with the shapes and types `score` and `generate` are called with.

    Returns:
        (keys, levels, record, ctx, rollout), each with a leading learner
        axis; the rollout holds one finished episode per level.
    """
    envs, steps = config.num_envs, config.num_steps * config.outer_loops
    lead = (learners, envs)
    levels = jax.tree_util.tree_map(
        lambda leaf: jnp.zeros((*lead, *leaf.shape), leaf.dtype), levels_lib.template()
    )
    record = LevelRecord(
        slot=jnp.full(lead, -1, jnp.int32),
        score=jnp.zeros(lead, jnp.float32),
        max_return=jnp.zeros(lead, jnp.float32),
        plays=jnp.zeros(lead, jnp.int32),
        depth=jnp.zeros(lead, jnp.int32),
    )
    ctx = Context(
        progress=jnp.zeros(learners, jnp.float32),
        kind=jnp.zeros(learners, jnp.int32),
        buffer_size=jnp.zeros(learners, jnp.int32),
        real_return=jnp.zeros(learners, jnp.float32),
    )
    shape = (learners, steps, envs)
    rollout = Rollout(
        reward=jnp.zeros(shape, jnp.float32),
        done=jnp.zeros(shape, bool).at[:, -1].set(True),
        value=jnp.zeros(shape, jnp.float32),
        advantage=jnp.zeros(shape, jnp.float32),
        achievements=jnp.zeros((*lead, NUM_ACHIEVEMENTS), jnp.float32),
    )
    keys = jnp.zeros((*lead, 2), jnp.uint32)
    return keys, levels, record, ctx, rollout


def steps_per_iteration(config: Config) -> int:
    """Return the environment steps one iteration adds, per learner."""
    return config.num_envs * config.num_steps * config.outer_loops


def make_trainer(
    config: Config, score_fn: Scorer, generate_fn: Generator = copy_parents
):
    """Build the compiled pieces of a training run for one teacher.

    Learners train side by side and share only the compiled program. Every
    array below carries a leading learner axis.

    Args:
        config: The run's settings.
        score_fn: The teacher's score with its parameters bound:
            (rollout, levels, record, ctx) -> scores [learners, envs].
        generate_fn: The teacher's generate with its parameters bound, one
            call per key: (keys, parents, record, ctx) -> levels.

    Returns:
        (init, begin, outer, finish).
        init(keys) -> Run, one learner per key.
        begin(runs) -> Run picks each learner's kind of batch and its levels,
        calling `generate_fn`, and resets every environment.
        outer(runs) -> (Run, Rollout, metrics) plays and trains one outer loop.
        finish(runs, rollout) -> (Run, finite, scores, metrics) calls
        `score_fn` and settles the replay buffer; `finite` is false for a
        learner whose scores hold NaN or infinity.
    """
    params_env = EnvParams(max_timesteps=config.num_steps * config.outer_loops)
    network = ActorCriticRNN(env_lib.NUM_ACTIONS)
    n_envs = config.num_envs
    total_updates = config.num_iterations * config.outer_loops
    observe = jax.vmap(env_lib.observe)
    step_envs = jax.vmap(env_lib.step, in_axes=(0, 0, 0, 0, None, None))
    random_levels = jax.vmap(levels_lib.random_level)

    def schedule(count):
        steps = config.num_minibatches * config.update_epochs
        return config.lr * (1.0 - (count // steps) / total_updates)

    optimiser = optax.chain(
        optax.clip_by_global_norm(config.max_grad_norm),
        optax.adam(learning_rate=schedule, eps=1e-5),
    )

    def context(run: Run) -> Context:
        return Context(
            progress=(run.iteration / config.num_iterations).astype(jnp.float32),
            kind=run.kind,
            buffer_size=run.buffer.size,
            real_return=run.real_return,
        )

    def init(key: jax.Array) -> Run:
        key, k_net, k_world = jax.random.split(key, 3)
        start = random_levels(jax.random.split(k_world, n_envs))
        obs = observe(start)
        memory = empty_memory(n_envs)
        starts = jnp.ones(n_envs, bool)
        params = network.init(k_net, memory, (obs[None], starts[None]))
        return Run(
            params=params,
            opt_state=optimiser.init(params),
            key=key,
            iteration=jnp.zeros((), jnp.int32),
            kind=jnp.asarray(RANDOM, jnp.int32),
            buffer=buffer_lib.empty(config.capacity),
            slot=jnp.full(n_envs, -1, jnp.int32),
            depth=jnp.zeros(n_envs, jnp.int32),
            start=start,
            state=start,
            obs=obs,
            memory=memory,
            starts=starts,
            ep_return=jnp.zeros(n_envs),
            ep_length=jnp.zeros(n_envs),
            best=jnp.zeros(n_envs),
            real_return=jnp.zeros(()),
        )

    def parents_of(run: Run):
        keys = jax.random.split(jax.random.fold_in(run.key, 1), n_envs)
        return keys, buffer_lib.record(run.buffer, run.slot, run.depth), context(run)

    def place(run: Run, children: EnvState) -> Run:
        key, k_kind, k_random, k_sample, k_valid = jax.random.split(run.key, 5)
        filled = run.buffer.size >= config.min_fill * config.capacity
        replay = filled & (jax.random.uniform(k_kind) < config.replay_rate)
        kind = jnp.where(
            run.kind == REPLAY, GENERATED, jnp.where(replay, REPLAY, RANDOM)
        ).astype(jnp.int32)
        drawn, slots = buffer_lib.sample(
            run.buffer, k_sample, n_envs, config.staleness, config.temperature
        )
        random = random_levels(jax.random.split(k_random, n_envs))
        children = jax.vmap(levels_lib.validate)(
            children, jax.random.split(k_valid, n_envs)
        )

        def pick(fresh, stored, made):
            return jnp.where(
                kind == RANDOM, fresh, jnp.where(kind == REPLAY, stored[slots], made)
            )

        levels = jax.tree_util.tree_map(pick, random, run.buffer.levels, children)
        replayed = kind == REPLAY
        kept = jax.tree_util.tree_map(
            lambda new, old: jnp.where(replayed, new, old),
            drawn._replace(levels=None),
            run.buffer._replace(levels=None),
        )
        depth = jnp.where(
            kind == RANDOM,
            0,
            jnp.where(replayed, run.buffer.depth[slots], run.depth + 1),
        )
        return run._replace(
            key=key,
            kind=kind,
            buffer=kept._replace(levels=run.buffer.levels),
            slot=jnp.where(replayed, slots, -1),
            depth=depth.astype(jnp.int32),
            start=levels,
            state=levels,
            obs=observe(levels),
            memory=empty_memory(n_envs),
            starts=jnp.ones(n_envs, bool),
            ep_return=jnp.zeros(n_envs),
            ep_length=jnp.zeros(n_envs),
            best=jnp.zeros(n_envs),
        )

    def begin(runs: Run) -> Run:
        keys, record, ctx = jax.vmap(parents_of)(runs)
        children = generate_fn(keys, runs.start, record, ctx)
        return jax.vmap(place)(runs, children)

    def rollout_step(carry, _):
        run, tally = carry
        key, k_act, k_env = jax.random.split(run.key, 3)
        memory, policy, value = network.apply(
            run.params, run.memory, (run.obs[None], run.starts[None])
        )
        action = policy.sample(seed=k_act)[0]
        result = step_envs(
            jax.random.split(k_env, n_envs),
            run.state,
            run.start,
            action,
            params_env,
            STATIC,
        )
        ep_return = run.ep_return + result.reward
        ep_length = run.ep_length + 1
        done = result.done.astype(jnp.float32)
        tally = Tally(
            episodes=tally.episodes + done,
            return_sum=tally.return_sum + done * ep_return,
            length_sum=tally.length_sum + done * ep_length,
            achievement_sum=tally.achievement_sum + done[:, None] * result.achievements,
        )
        transition = Transition(
            starts=run.starts,
            action=action,
            value=value[0],
            reward=result.reward,
            done=result.done,
            log_prob=policy.log_prob(action[None])[0],
            obs=run.obs,
        )
        run = run._replace(
            key=key,
            state=result.state,
            obs=result.obs,
            memory=memory,
            starts=result.done,
            ep_return=jnp.where(result.done, 0.0, ep_return),
            ep_length=jnp.where(result.done, 0.0, ep_length),
            best=jnp.where(result.done, jnp.maximum(run.best, ep_return), run.best),
        )
        return (run, tally), transition

    def loss_fn(params, memory, traj: Transition, advantages, targets):
        _, policy, value = network.apply(params, memory, (traj.obs, traj.starts))
        log_prob = policy.log_prob(traj.action)
        clipped_value = traj.value + (value - traj.value).clip(
            -config.clip_eps, config.clip_eps
        )
        value_loss = (
            0.5
            * jnp.maximum(
                jnp.square(value - targets), jnp.square(clipped_value - targets)
            ).mean()
        )
        ratio = jnp.exp(log_prob - traj.log_prob)
        advantages = (advantages - advantages.mean()) / (advantages.std() + 1e-8)
        actor_loss = -jnp.minimum(
            ratio * advantages,
            jnp.clip(ratio, 1.0 - config.clip_eps, 1.0 + config.clip_eps) * advantages,
        ).mean()
        entropy = policy.entropy().mean()
        loss = actor_loss + config.vf_coef * value_loss - config.ent_coef * entropy
        approx_kl = (traj.log_prob - log_prob).mean()
        return loss, jnp.stack([actor_loss, value_loss, entropy, approx_kl])

    def update(carry, _):
        """One inner loop: `num_steps` of play, advantages, then PPO epochs."""
        run, tally = carry
        memory_before = run.memory
        (run, tally), traj = jax.lax.scan(
            rollout_step, (run, tally), None, config.num_steps
        )
        _, _, last_value = network.apply(
            run.params, run.memory, (run.obs[None], run.starts[None])
        )

        def gae_step(carry, inputs):
            gae, next_value, next_start = carry
            start, value, reward = inputs
            keep = 1.0 - next_start
            delta = reward + config.gamma * next_value * keep - value
            gae = delta + config.gamma * config.gae_lambda * keep * gae
            return (gae, value, start.astype(jnp.float32)), gae

        _, advantages = jax.lax.scan(
            gae_step,
            (jnp.zeros(n_envs), last_value[0], run.starts.astype(jnp.float32)),
            (traj.starts, traj.value, traj.reward),
            reverse=True,
            unroll=GAE_UNROLL,
        )
        targets = advantages + traj.value

        def epoch(carry, _):
            params, opt_state, key = carry
            key, k_perm = jax.random.split(key)
            order = jax.random.permutation(k_perm, n_envs)

            def split(leaf, env_axis):
                leaf = jnp.take(leaf, order, axis=env_axis)
                leaf = jnp.moveaxis(leaf, env_axis, 0)
                leaf = leaf.reshape((config.num_minibatches, -1) + leaf.shape[1:])
                return jnp.moveaxis(leaf, 1, env_axis + 1)

            batches = (
                split(memory_before, 0),
                jax.tree_util.tree_map(lambda leaf: split(leaf, 1), traj),
                split(advantages, 1),
                split(targets, 1),
            )

            def minibatch(carry, batch):
                params, opt_state = carry
                grads, parts = jax.grad(loss_fn, has_aux=True)(params, *batch)
                updates, opt_state = optimiser.update(grads, opt_state, params)
                return (optax.apply_updates(params, updates), opt_state), parts

            (params, opt_state), parts = jax.lax.scan(
                minibatch, (params, opt_state), batches
            )
            return (params, opt_state, key), parts.mean(axis=0)

        (params, opt_state, key), parts = jax.lax.scan(
            epoch, (run.params, run.opt_state, run.key), None, config.update_epochs
        )
        run = run._replace(params=params, opt_state=opt_state, key=key)
        played = (traj.reward, traj.done, traj.value, advantages)
        return (run, tally), (parts.mean(axis=0), played)

    def outer_one(run: Run):
        tally = Tally(
            episodes=jnp.zeros(n_envs),
            return_sum=jnp.zeros(n_envs),
            length_sum=jnp.zeros(n_envs),
            achievement_sum=jnp.zeros((n_envs, NUM_ACHIEVEMENTS)),
        )
        (run, tally), (parts, played) = jax.lax.scan(
            update, (run, tally), None, config.outer_loops
        )
        reward, done, value, advantage = (leaf.reshape((-1, n_envs)) for leaf in played)
        finished = jnp.maximum(tally.episodes, 1.0)
        rollout = Rollout(
            reward=reward,
            done=done,
            value=value,
            advantage=advantage,
            achievements=tally.achievement_sum / finished[:, None],
        )
        episodes = tally.episodes.sum()
        count = jnp.maximum(episodes, 1.0)
        mean_return = tally.return_sum.sum() / count
        metrics = {
            "kind": run.kind,
            "episodes": episodes,
            "return": mean_return,
            "episode_length": tally.length_sum.sum() / count,
            "achievements": tally.achievement_sum.sum() / count,
            **dict(zip(LOSS_PARTS, parts.mean(axis=0), strict=True)),
        }
        real_return = jnp.where(run.kind == RANDOM, mean_return, run.real_return)
        return run._replace(real_return=real_return), rollout, metrics

    def describe(run: Run):
        held = buffer_lib.record(run.buffer, run.slot, run.depth)
        best = jnp.maximum(held.max_return, run.best)
        return held._replace(max_return=best), context(run)

    def settle(run: Run, record: LevelRecord, scores: jax.Array):
        if scores.shape != (n_envs,):
            raise ScoreRunError(
                f"score must return one value per environment, shape ({n_envs},); "
                f"it returned shape {scores.shape}"
            )
        scores = scores.astype(jnp.float32)
        finite = jnp.isfinite(scores).all()
        usable = jnp.where(jnp.isfinite(scores), scores, 0.0)
        replayed = run.kind == REPLAY
        settled = buffer_lib.update(run.buffer, run.slot, usable, record.max_return)
        settled, slots = buffer_lib.insert(
            settled,
            run.start,
            usable,
            record.max_return,
            run.depth,
            config.staleness,
            config.temperature,
            enabled=~replayed,
        )
        metrics = {
            "score_mean": usable.mean(),
            "score_min": usable.min(),
            "score_max": usable.max(),
            "admitted": jnp.where(replayed, 0, (slots >= 0).sum()),
            **buffer_lib.summary(settled, config.staleness, config.temperature),
        }
        run = run._replace(
            buffer=settled,
            slot=jnp.where(replayed, run.slot, slots),
            iteration=run.iteration + 1,
        )
        return run, finite, metrics

    def finish(runs: Run, rollout: Rollout):
        record, ctx = jax.vmap(describe)(runs)
        scores = jnp.asarray(score_fn(rollout, runs.start, record, ctx))
        runs, finite, metrics = jax.vmap(settle)(runs, record, scores)
        return runs, finite, scores, metrics

    return jax.vmap(init), begin, jax.vmap(outer_one), finish
