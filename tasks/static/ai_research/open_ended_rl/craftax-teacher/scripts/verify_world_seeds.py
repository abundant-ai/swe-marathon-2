"""Prove that no evaluation world is a world any learner trained on. Author-side.

A Craftax world is a function of one random key. This computes the key of
every world a verifier training run generates, for every private training
and calibration seed over a full run, and the key of every evaluation world,
and looks for a key in both sets. It follows the keys only, so it trains
nothing: the trainer's keys never depend on what the learner does.

    experiment/venv/bin/python scripts/verify_world_seeds.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import jax
import jax.numpy as jnp
import numpy as np

TASK = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(TASK / "common"), str(TASK / "scripts")]

import prepare
from craftax.craftax.craftax_state import EnvParams, StaticEnvParams
from craftax.craftax.world_gen.world_gen import generate_world
from craftax_teacher import train
from craftax_teacher.trainer import Config

# The lines of the trainer this script mirrors. If one changes, stop: the
# mirror below would no longer be the trainer's key sequence.
MIRRORED = {
    "common/craftax_teacher/trainer.py": [
        "key, k_net, k_world = jax.random.split(key, 3)",
        "state = build(spec, jax.random.split(k_world, n_envs), params_env, static)",
        "key, k_levels, k_world = jax.random.split(run.key, 3)",
        "start = build(spec, jax.random.split(k_world, n_envs), params_env, static)",
        "key, k_act, k_env = jax.random.split(run.key, 3)",
        "key, k_perm = jax.random.split(key)",
        "key, k_world = jax.random.split(key)",
        "start = build(spec, jax.random.split(k_world, num_worlds), params_env, static)",
    ],
    "common/craftax_teacher/levels.py": [
        "world_key, place_key = jax.random.split(key)",
        "world_key = jnp.where(spec.fixed_world, jax.random.PRNGKey(spec.seed), world_key)",
        "plain = generate_world(world_key, params, static)",
    ],
    "common/craftax_teacher/train.py": [
        "runs = jax.jit(init)(jnp.stack([jax.random.PRNGKey(seed) for seed in seeds]))",
        "scored = evaluate(params, jax.random.PRNGKey(seed))",
    ],
}


def world_keys(env_keys: jax.Array) -> jax.Array:
    """The key `build_level` hands the world generator, per environment key."""
    return jax.vmap(lambda key: jax.random.split(key)[0])(env_keys)


def training_world_keys(seed: jax.Array, config: Config) -> jax.Array:
    """Every world key one training run uses, [windows + 1, envs, 2]."""
    key, _, k_world = jax.random.split(jax.random.PRNGKey(seed), 3)
    at_start = world_keys(jax.random.split(k_world, config.num_envs))

    def window(key, _):
        key, _, k_world = jax.random.split(key, 3)
        keys = world_keys(jax.random.split(k_world, config.num_envs))

        def update(key, _):
            key, _ = jax.lax.scan(
                lambda k, _: (jax.random.split(k, 3)[0], None),
                key,
                None,
                config.num_steps,
            )
            key, _ = jax.lax.scan(
                lambda k, _: (jax.random.split(k)[0], None),
                key,
                None,
                config.update_epochs,
            )
            return key, None

        key, _ = jax.lax.scan(update, key, None, config.window_updates)
        return key, keys

    _, later = jax.lax.scan(window, key, None, config.num_windows)
    return jnp.concatenate([at_start[None], later])


def evaluation_world_keys(seed: int, worlds: int) -> jax.Array:
    """Every world key one evaluation uses, [worlds, 2]."""
    _, k_world = jax.random.split(jax.random.PRNGKey(seed))
    return world_keys(jax.random.split(k_world, worlds))


def packed(keys: jax.Array) -> np.ndarray:
    """Keys as single 64-bit numbers, so sets of them can be compared."""
    flat = np.asarray(keys, dtype=np.uint64).reshape(-1, 2)
    return (flat[:, 0] << np.uint64(32)) | flat[:, 1]


def main() -> None:
    """Compute both key sets, compare them, and print the findings as JSON."""
    for name, lines in MIRRORED.items():
        source = (TASK / name).read_text()
        for line in lines:
            assert line in source, f"{name} no longer holds: {line}"
    private = prepare.SEEDS
    config = train.config_for_total_steps(int(private["total_steps"]))
    seeds = private["train_seeds"] + private["calibration_seeds"]
    trained = jax.jit(jax.vmap(lambda seed: training_world_keys(seed, config)))(
        jnp.asarray(seeds)
    )
    evaluated = evaluation_world_keys(private["worlds_seed"], private["eval_worlds"])
    # The film's world, and the worlds the training command's own report uses.
    _, film = jax.random.split(jax.random.PRNGKey(private["worlds_seed"] + 1))
    film = world_keys(film[None])
    reported = evaluation_world_keys(123, train.REPORT_WORLDS)

    n_real = max(1, round(config.real_share * config.num_envs))
    train_all, eval_all = packed(trained), packed(evaluated)
    train_real = packed(trained[:, :, :n_real])
    # A level may pin a world with fixed_world and a seed S; its key is then
    # PRNGKey(S), whose first word is 0. No evaluation key has that form.
    reachable_by_fixed_seed = int((np.asarray(evaluated)[:, 0] == 0).sum())

    # Worlds themselves, on a sample: same key, same world; other key, other world.
    params, static = EnvParams(), StaticEnvParams()
    make = jax.jit(jax.vmap(lambda key: generate_world(key, params, static).map))
    sample_eval = np.asarray(make(evaluated[:8]))
    sample_train = np.asarray(make(trained[0, 1, :8]))
    again = np.asarray(make(evaluated[:8]))
    differing = sum(not np.array_equal(a, b) for a in sample_eval for b in sample_train)
    print(
        json.dumps(
            {
                "training_runs_checked": len(seeds),
                "windows_per_run": config.num_windows,
                "training_world_keys": int(train_all.size),
                "distinct_training_world_keys": int(np.unique(train_all).size),
                "of_which_real_game": int(train_real.size),
                "evaluation_world_keys": int(eval_all.size),
                "distinct_evaluation_world_keys": int(np.unique(eval_all).size),
                "keys_in_both_training_and_evaluation": int(
                    np.intersect1d(train_all, eval_all).size
                ),
                "film_world_in_training": int(np.isin(packed(film), train_all).sum()),
                "film_world_in_evaluation": int(np.isin(packed(film), eval_all).sum()),
                "report_worlds_in_evaluation": int(
                    np.intersect1d(packed(reported), eval_all).size
                ),
                "evaluation_keys_a_fixed_seed_level_could_name": reachable_by_fixed_seed,
                "sample_same_key_same_world": bool(np.array_equal(sample_eval, again)),
                "sample_world_pairs_compared": 64,
                "sample_world_pairs_differing": differing,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
