"""Measure the replay-learner ceiling: soft actor-critic or DQN at the task's own run length.

This is an authoring tool. It is the kind of learner the task forbids (replay
buffer, target networks, mini-batches), run on the same simulator for the same
number of steps and scored the same way as a candidate's run: the mean return
of the episodes that finish in the last 10% of steps, collected while learning.
Its scores are the "raw score 1" reference points in ``tests/private/eval.json``.

Standard settings (Haarnoja et al., 2018): two hidden layers of 256, Adam at
3e-4, batch 256, one update per step, target rate 0.005, learned temperature,
5,000 uniformly random steps before learning starts.

The MinAtar games use DQN with the settings of Young and Tian (2019): one
convolution of 16 3x3 filters and a hidden layer of 128, batch 32, a buffer of
100,000 transitions, a target network copied every 1,000 steps, and epsilon
annealed from 1 to 0.1 over the first 100,000 steps, with Adam at 2.5e-4.

Usage:
    python scripts/replay_ceiling.py --tasks HalfCheetah Walker2d Ant --seeds 3 --out runs.json
"""

from __future__ import annotations

import argparse
import json
import os
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

os.environ.setdefault("JAX_PLATFORMS", "cpu")
os.environ.setdefault(
    "XLA_FLAGS", "--xla_cpu_multi_thread_eigen=false intra_op_parallelism_threads=1"
)

HIDDEN = 256
BATCH = 256
RATE = 3e-4
GAMMA = 0.99
TAU = 0.005
WARMUP = 5_000


def one_run(job: tuple[str, int, int]) -> dict:
    """Train soft actor-critic on one task and seed and return the run's record."""
    import gymnasium
    import jax
    import jax.numpy as jnp
    import numpy as np

    name, seed, steps = job
    env = gymnasium.make(f"{name}-v4")
    obs_dim = env.observation_space.shape[0]
    act_dim = env.action_space.shape[0]
    high = jnp.asarray(env.action_space.high, jnp.float32)

    def dense(key, fan_in, fan_out):
        bound = 1.0 / np.sqrt(fan_in)
        w_key, b_key = jax.random.split(key)
        return {
            "w": jax.random.uniform(
                w_key, (fan_in, fan_out), minval=-bound, maxval=bound
            ),
            "b": jax.random.uniform(b_key, (fan_out,), minval=-bound, maxval=bound),
        }

    def mlp_init(key, sizes):
        keys = jax.random.split(key, len(sizes) - 1)
        return [dense(k, a, b) for k, a, b in zip(keys, sizes[:-1], sizes[1:])]

    def mlp(params, x):
        for layer in params[:-1]:
            x = jax.nn.relu(x @ layer["w"] + layer["b"])
        return x @ params[-1]["w"] + params[-1]["b"]

    def sample(actor, obs, key):
        mean, log_std = jnp.split(mlp(actor, obs), 2, axis=-1)
        log_std = jnp.clip(log_std, -20.0, 2.0)
        raw = mean + jnp.exp(log_std) * jax.random.normal(key, mean.shape)
        squashed = jnp.tanh(raw)
        log_prob = jnp.sum(
            -0.5 * ((raw - mean) / jnp.exp(log_std)) ** 2
            - log_std
            - 0.5 * jnp.log(2 * jnp.pi)
            - jnp.log(1.0 - squashed**2 + 1e-6),
            axis=-1,
        )
        return squashed * high, log_prob

    def q_values(critics, obs, action):
        x = jnp.concatenate([obs, action / high], axis=-1)
        return jnp.stack([mlp(c, x)[..., 0] for c in critics])

    def adam(params, grads, moments, count):
        m, v = moments
        m = jax.tree.map(lambda a, g: 0.9 * a + 0.1 * g, m, grads)
        v = jax.tree.map(lambda a, g: 0.999 * a + 0.001 * g * g, v, grads)
        scale = RATE * jnp.sqrt(1.0 - 0.999**count) / (1.0 - 0.9**count)
        params = jax.tree.map(
            lambda p, a, b: p - scale * a / (jnp.sqrt(b) + 1e-8), params, m, v
        )
        return params, (m, v)

    key = jax.random.PRNGKey(seed)
    key, a_key, c1, c2 = jax.random.split(key, 4)
    learn = {
        "actor": mlp_init(a_key, [obs_dim, HIDDEN, HIDDEN, 2 * act_dim]),
        "critics": [
            mlp_init(k, [obs_dim + act_dim, HIDDEN, HIDDEN, 1]) for k in (c1, c2)
        ],
        "log_alpha": jnp.zeros(()),
    }
    zeros = jax.tree.map(jnp.zeros_like, learn)
    state = {
        "learn": learn,
        "target": learn["critics"],
        "moments": (zeros, zeros),
        "count": jnp.zeros(()),
    }

    @jax.jit
    def update(state, batch, key):
        obs, action, reward, next_obs, done = batch
        learn, target = state["learn"], state["target"]
        next_key, pi_key = jax.random.split(key)
        next_action, next_log_prob = sample(learn["actor"], next_obs, next_key)
        alpha = jnp.exp(learn["log_alpha"])
        backup = reward + GAMMA * (1.0 - done) * (
            jnp.min(q_values(target, next_obs, next_action), axis=0)
            - alpha * next_log_prob
        )

        def loss(learn):
            critic_loss = jnp.mean(
                (q_values(learn["critics"], obs, action) - backup[None]) ** 2
            )
            pi_action, log_prob = sample(learn["actor"], obs, pi_key)
            frozen = jax.lax.stop_gradient(learn["critics"])
            actor_loss = jnp.mean(
                jax.lax.stop_gradient(jnp.exp(learn["log_alpha"])) * log_prob
                - jnp.min(q_values(frozen, obs, pi_action), axis=0)
            )
            alpha_loss = -jnp.mean(
                learn["log_alpha"] * jax.lax.stop_gradient(log_prob - act_dim)
            )
            return critic_loss + actor_loss + alpha_loss

        count = state["count"] + 1.0
        learn, moments = adam(learn, jax.grad(loss)(learn), state["moments"], count)
        target = jax.tree.map(
            lambda t, c: (1.0 - TAU) * t + TAU * c, target, learn["critics"]
        )
        return {"learn": learn, "target": target, "moments": moments, "count": count}

    act = jax.jit(lambda actor, obs, key: sample(actor, obs, key)[0])

    rng = np.random.default_rng(seed)
    buffer = {
        "obs": np.zeros((steps, obs_dim), np.float32),
        "action": np.zeros((steps, act_dim), np.float32),
        "reward": np.zeros((steps,), np.float32),
        "next_obs": np.zeros((steps, obs_dim), np.float32),
        "done": np.zeros((steps,), np.float32),
    }
    obs, _ = env.reset(seed=seed)
    episode_return, episodes = 0.0, []
    for step in range(steps):
        if step < WARMUP:
            action = env.action_space.sample()
        else:
            key, act_key = jax.random.split(key)
            action = np.asarray(
                act(state["learn"]["actor"], jnp.asarray(obs, jnp.float32), act_key)
            )
        next_obs, reward, terminated, truncated, _ = env.step(action)
        for field, value in zip(
            buffer, (obs, action, reward, next_obs, float(terminated))
        ):
            buffer[field][step] = value
        episode_return += float(reward)
        obs = next_obs
        if terminated or truncated:
            episodes.append((step + 1, episode_return))
            episode_return = 0.0
            obs, _ = env.reset()
        if step >= WARMUP:
            index = rng.integers(0, step + 1, BATCH)
            key, update_key = jax.random.split(key)
            state = update(
                state,
                tuple(jnp.asarray(buffer[field][index]) for field in buffer),
                update_key,
            )
    window = [value for end, value in episodes if end > 0.9 * steps]
    score = sum(window) / len(window) if window else None
    print(f"{name} seed {seed}: {score}", flush=True)
    return {
        "kind": "replay",
        "task": name,
        "seed": seed,
        "steps": steps,
        "score": score,
        "episodes": episodes,
    }


def dqn_run(job: tuple[str, int, int]) -> dict:
    """Train DQN on one MinAtar game and seed and return the run's record."""
    import jax
    import jax.numpy as jnp
    import numpy as np
    from runner.tasks import make_task

    name, seed, steps = job
    task = make_task(name)
    shape = task.observation_spec.shape
    actions = task.action_spec.num_actions
    capacity, batch_size, copy_every, anneal, rate = 100_000, 32, 1_000, 100_000, 2.5e-4
    key = jax.random.PRNGKey(seed)
    k1, k2, k3 = jax.random.split(key, 3)
    flat = 8 * 8 * 16
    params = {
        "conv": jax.random.normal(k1, (3, 3, shape[-1], 16))
        * np.sqrt(2.0 / (9 * shape[-1])),
        "conv_b": jnp.zeros((16,)),
        "w1": jax.random.normal(k2, (flat, 128)) * np.sqrt(2.0 / flat),
        "b1": jnp.zeros((128,)),
        "w2": jax.random.normal(k3, (128, actions)) * np.sqrt(1.0 / 128),
        "b2": jnp.zeros((actions,)),
    }

    def q(params, obs):
        x = jax.lax.conv_general_dilated(
            obs,
            params["conv"],
            (1, 1),
            "VALID",
            dimension_numbers=("NHWC", "HWIO", "NHWC"),
        )
        x = jax.nn.relu(x + params["conv_b"]).reshape(obs.shape[0], -1)
        return (
            jax.nn.relu(x @ params["w1"] + params["b1"]) @ params["w2"] + params["b2"]
        )

    zeros = jax.tree.map(jnp.zeros_like, params)
    state = {"params": params, "m": zeros, "v": zeros, "count": jnp.zeros(())}

    @jax.jit
    def update(state, target, batch):
        obs, action, reward, next_obs, done = batch
        backup = reward + GAMMA * (1.0 - done) * jnp.max(q(target, next_obs), axis=-1)

        def loss(params):
            chosen = jnp.take_along_axis(q(params, obs), action[:, None], axis=-1)[:, 0]
            error = chosen - backup
            return jnp.mean(
                jnp.where(jnp.abs(error) < 1.0, 0.5 * error**2, jnp.abs(error) - 0.5)
            )

        grads = jax.grad(loss)(state["params"])
        count = state["count"] + 1.0
        m = jax.tree.map(lambda a, g: 0.9 * a + 0.1 * g, state["m"], grads)
        v = jax.tree.map(lambda a, g: 0.999 * a + 0.001 * g * g, state["v"], grads)
        scale = rate * jnp.sqrt(1.0 - 0.999**count) / (1.0 - 0.9**count)
        params = jax.tree.map(
            lambda p, a, b: p - scale * a / (jnp.sqrt(b) + 1e-8), state["params"], m, v
        )
        return {"params": params, "m": m, "v": v, "count": count}

    greedy = jax.jit(lambda params, obs: jnp.argmax(q(params, obs[None])[0]))
    rng = np.random.default_rng(seed)
    buffer = {
        "obs": np.zeros((capacity, *shape), np.float32),
        "action": np.zeros((capacity,), np.int32),
        "reward": np.zeros((capacity,), np.float32),
        "next_obs": np.zeros((capacity, *shape), np.float32),
        "done": np.zeros((capacity,), np.float32),
    }
    obs = task.reset(seed)
    target = state["params"]
    episode_return, episodes = 0.0, []
    for step in range(steps):
        epsilon = max(0.1, 1.0 - 0.9 * step / anneal)
        if step < WARMUP or rng.random() < epsilon:
            action = int(rng.integers(actions))
        else:
            action = int(greedy(state["params"], jnp.asarray(obs)))
        result = task.step(action)
        slot = step % capacity
        for field, value in zip(
            buffer,
            (obs, action, result.reward, result.observation, float(result.terminated)),
        ):
            buffer[field][slot] = value
        episode_return += result.reward
        obs = result.observation
        if result.terminated or result.truncated:
            episodes.append((step + 1, episode_return))
            episode_return = 0.0
            obs = task.reset()
        if step >= WARMUP:
            index = rng.integers(0, min(step + 1, capacity), batch_size)
            state = update(
                state,
                target,
                tuple(jnp.asarray(buffer[field][index]) for field in buffer),
            )
            if step % copy_every == 0:
                target = state["params"]
    window = [value for end, value in episodes if end > 0.9 * steps]
    score = sum(window) / len(window) if window else None
    print(f"{name} seed {seed}: {score}", flush=True)
    return {
        "kind": "replay",
        "task": name,
        "seed": seed,
        "steps": steps,
        "score": score,
        "episodes": episodes,
    }


def any_run(job: tuple[str, int, int]) -> dict:
    """Dispatch a task to DQN (MinAtar) or soft actor-critic (MuJoCo)."""
    from runner.profile import MINATAR

    return dqn_run(job) if job[0] in MINATAR else one_run(job)


def main() -> int:
    """Run every task and seed and write the records."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--tasks", nargs="+", required=True)
    parser.add_argument("--seeds", type=int, default=3)
    parser.add_argument("--steps", type=int, default=200_000)
    parser.add_argument("--jobs", type=int, default=os.cpu_count())
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    jobs = [
        (name, 50_000 + seed, args.steps)
        for seed in range(args.seeds)
        for name in args.tasks
    ]
    with ProcessPoolExecutor(args.jobs) as pool:
        runs = list(pool.map(any_run, jobs))
    args.out.write_text(json.dumps(runs))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
