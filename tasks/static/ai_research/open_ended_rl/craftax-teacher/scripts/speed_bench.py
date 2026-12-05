"""Time the locked trainer on one GPU. Runs inside the GPU container.

Prints one JSON line per measurement. Author-side tooling; never shipped.
"""

from __future__ import annotations

import argparse
import json
import time

import jax
import jax.numpy as jnp
from craftax_teacher import archive as archive_lib
from craftax_teacher import levels
from craftax_teacher.trainer import (
    Config,
    make_evaluator,
    make_trainer,
    uniform_weights,
)


def sample_children(key: jax.Array, count: int) -> levels.LevelSpec:
    """Make varied practice levels so timing includes real level building.

    Args:
        key: Randomness for the levels.
        count: Number of levels.

    Returns:
        A validated batch of levels with random floors, inventories, block
        placements, single-achievement goals and horizons.
    """
    k = jax.random.split(key, 6)
    root = levels.real_game_spec()
    batch = jax.tree_util.tree_map(
        lambda leaf: jnp.repeat(leaf[None], count, axis=0), root
    )
    goal = (
        jax.nn.one_hot(
            jax.random.randint(k[0], (count,), 0, 22), levels.NUM_ACHIEVEMENTS
        )
        > 0
    )
    batch = batch._replace(
        floor=jax.random.randint(k[1], (count,), 0, 3),
        inventory=jax.random.randint(k[2], batch.inventory.shape, 0, 5),
        placements=jax.random.randint(k[3], batch.placements.shape, 1, 12),
        goal=goal,
        horizon=jax.random.randint(k[4], (count,), 256, 4096),
    )
    return levels.validate(batch)


def time_training(students: int, windows: int, config: Config) -> dict:
    """Train `students` packed learners for `windows` windows and time it.

    Args:
        students: Learners batched on this GPU.
        windows: Windows to time after one warm-up window that compiles.
        config: Trainer settings.

    Returns:
        Steps per second in total and per learner, compile time, and the mean
        real-game return of each timed window.
    """
    init, score, window, _, _ = make_trainer(config, uniform_weights)
    keys = jax.random.split(jax.random.PRNGKey(0), students)
    runs = jax.jit(init)(keys)
    kids = sample_children(jax.random.PRNGKey(1), 64)
    grown = [
        archive_lib.add_children(
            jax.tree_util.tree_map(lambda leaf, i=i: leaf[i], runs.archive),
            kids,
            jnp.zeros(64, jnp.int32),
        )
        for i in range(students)
    ]
    runs = runs._replace(
        archive=jax.tree_util.tree_map(lambda *x: jnp.stack(x), *grown)
    )
    score_levels, train_window = jax.jit(score), jax.jit(window)

    def one_window(runs):
        _, replay, _, _ = score_levels(runs.archive, runs.window)
        return train_window(runs, replay)

    start = time.time()
    runs, metrics = one_window(runs)
    jax.block_until_ready(metrics)
    compile_s = time.time() - start
    returns = [metrics["real_return"].mean().item()]
    start = time.time()
    for _ in range(windows):
        runs, metrics = one_window(runs)
        returns.append(metrics["real_return"].mean().item())
    jax.block_until_ready(runs.params)
    elapsed = time.time() - start
    steps = (
        students * windows * config.window_updates * config.num_steps * config.num_envs
    )
    return {
        "test": "train",
        "students": students,
        "windows": windows,
        "first_window_s": round(compile_s, 1),
        "seconds": round(elapsed, 1),
        "sps_total": round(steps / elapsed),
        "sps_per_student": round(steps / elapsed / students),
        "hours_per_1b_per_student": round(1e9 / (steps / elapsed / students) / 3600, 2),
        "real_return_by_window": [round(r, 2) for r in returns],
        "practice_success_last": round(metrics["practice_success"].mean().item(), 3),
    }


def time_evaluation(worlds: int, steps: int) -> dict:
    """Time scoring an untrained learner on the real game.

    Args:
        worlds: Worlds played in parallel.
        steps: Step cap per world.

    Returns:
        Seconds for the compiled call and its steps per second.
    """
    config = Config()
    init, _, _, _, _ = make_trainer(config, uniform_weights)
    runs = jax.jit(init)(jax.random.PRNGKey(0)[None])
    params = jax.tree_util.tree_map(lambda leaf: leaf[0], runs.params)
    evaluate = jax.jit(make_evaluator(worlds, steps))
    out = evaluate(params, jax.random.PRNGKey(1))
    jax.block_until_ready(out)
    start = time.time()
    out = evaluate(params, jax.random.PRNGKey(2))
    jax.block_until_ready(out)
    elapsed = time.time() - start
    return {
        "test": "evaluate",
        "worlds": worlds,
        "steps": steps,
        "seconds": round(elapsed, 1),
        "sps": round(worlds * steps / elapsed),
        "return": round(out["return"].item(), 2),
        "length": round(out["length"].item(), 1),
    }


def main() -> None:
    """Parse the command line, run the requested measurement, print JSON."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--students", type=int, default=1)
    parser.add_argument("--windows", type=int, default=2)
    parser.add_argument("--evaluate", action="store_true")
    args = parser.parse_args()
    info = {"devices": [str(d) for d in jax.devices()], "jax": jax.__version__}
    if args.evaluate:
        result = time_evaluation(4096, 2000)
    else:
        result = time_training(args.students, args.windows, Config())
    print(json.dumps({**info, **result}), flush=True)


if __name__ == "__main__":
    main()
