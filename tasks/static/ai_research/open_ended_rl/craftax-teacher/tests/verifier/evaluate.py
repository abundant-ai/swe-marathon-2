"""Score trained learners on the evaluation worlds. Never shipped to the solver."""

from __future__ import annotations

from typing import Any

import jax
import jax.numpy as jnp
import numpy as np
from craftax.craftax.constants import Achievement
from craftax.craftax.craftax_state import EnvParams
from craftax_teacher import env as env_lib
from craftax_teacher import levels as levels_lib
from craftax_teacher.levels import NUM_ACHIEVEMENTS, STATIC
from craftax_teacher.student import ActorCriticRNN, empty_memory

ACHIEVEMENT_NAMES = [member.name for member in Achievement]


def make_evaluator(worlds_seed: int, num_worlds: int, attempts: int, max_steps: int):
    """Build a compiled scorer for a trained learner on the real game.

    The worlds are the game's own, from the keys PRNGKey(worlds_seed) splits
    into. Each is played `attempts` times, one episode each, cut at
    `max_steps`.

    Returns:
        evaluate(params, key) -> dict with "return" (mean episode return),
        "by_world" (mean return per world), "length" (mean episode length)
        and "achievements" (share of episodes that unlocked each).
    """
    params_env = EnvParams()
    network = ActorCriticRNN(env_lib.NUM_ACTIONS)
    count = num_worlds * attempts
    step_envs = jax.vmap(env_lib.step, in_axes=(0, 0, 0, 0, None, None))

    def evaluate(params, key: jax.Array) -> dict[str, jax.Array]:
        worlds = jax.vmap(levels_lib.random_level)(
            jax.random.split(jax.random.PRNGKey(worlds_seed), num_worlds)
        )
        start = jax.tree_util.tree_map(
            lambda leaf: jnp.repeat(leaf, attempts, axis=0), worlds
        )
        obs = jax.vmap(env_lib.observe)(start)

        def play(carry, _):
            state, obs, memory, starts, alive, total, length, unlocked, key = carry
            key, k_act, k_env = jax.random.split(key, 3)
            memory, policy, _ = network.apply(params, memory, (obs[None], starts[None]))
            action = policy.sample(seed=k_act)[0]
            result = step_envs(
                jax.random.split(k_env, count), state, start, action, params_env, STATIC
            )
            total = total + alive * result.reward
            length = length + alive
            unlocked = jnp.where(alive[:, None] > 0, result.achievements, unlocked)
            alive = alive * (1.0 - result.done)
            carry = (
                result.state,
                result.obs,
                memory,
                result.done,
                alive,
                total,
                length,
                unlocked,
                key,
            )
            return carry, None

        carry = (
            start,
            obs,
            empty_memory(count),
            jnp.ones(count, bool),
            jnp.ones(count),
            jnp.zeros(count),
            jnp.zeros(count),
            jnp.zeros((count, NUM_ACHIEVEMENTS), bool),
            key,
        )
        (_, _, _, _, _, total, length, unlocked, _), _ = jax.lax.scan(
            play, carry, None, max_steps
        )
        return {
            "return": total.mean(),
            "by_world": total.reshape(num_worlds, attempts).mean(axis=1),
            "length": length.mean(),
            "achievements": unlocked.astype(jnp.float32).mean(axis=0),
        }

    return evaluate


def report_outcome(
    params: Any, learners: int, seed: int, worlds: int, attempts: int, steps: int
) -> list[dict]:
    """Score trained learners; see `make_evaluator`.

    Returns:
        Per learner, "outcome" (mean episode return), "by_world", "length"
        and "achievements" (name to unlock rate).
    """
    evaluate = jax.jit(
        jax.vmap(make_evaluator(seed, worlds, attempts, steps), in_axes=(0, None))
    )
    scored = evaluate(params, jax.random.PRNGKey(seed))
    return [
        {
            "outcome": round(float(scored["return"][i]), 3),
            "by_world": np.round(np.asarray(scored["by_world"][i]), 3).tolist(),
            "length": round(float(scored["length"][i]), 1),
            "achievements": {
                name: round(float(rate), 4)
                for name, rate in zip(
                    ACHIEVEMENT_NAMES, scored["achievements"][i], strict=True
                )
            },
        }
        for i in range(learners)
    ]
