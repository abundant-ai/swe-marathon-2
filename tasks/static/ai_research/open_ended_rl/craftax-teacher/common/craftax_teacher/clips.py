"""Film clips of the learner playing, while it trains.

Every few iterations the training command plays the first learner's current
policy on the level the first environment of the batch just played. A clip
is one episode, cut at CLIP_STEPS, written as an MP4 under `clips/` in the
run's `--out` folder:

    clips/batch_level_iteration_0005.mp4

The learner acts on its own small picture; the film shows the same states
with Craftax's 16-pixel tiles, each pixel drawn SCALE times larger.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import jax
import numpy as np
from craftax.craftax.constants import BLOCK_PIXEL_SIZE_IMG
from craftax.craftax.craftax_state import EnvParams, EnvState

from craftax_teacher import env as env_lib
from craftax_teacher.levels import STATIC
from craftax_teacher.student import ActorCriticRNN, empty_memory
from craftax_teacher.trainer import KIND_NAMES

CLIP_STEPS = 2048
SCALE = 2
FPS = 15
CLIP_SEED = 0


def make_player(steps: int = CLIP_STEPS) -> Callable[..., tuple[jax.Array, ...]]:
    """Build the compiled function that plays one episode and draws it.

    Returns:
        play(params, start, key) -> (frames, alive, rewards), each [steps]:
        the picture before each step, whether the episode was still running,
        and the game's reward.
    """
    network = ActorCriticRNN(env_lib.NUM_ACTIONS)
    params_env = EnvParams()

    def play(params: Any, start: EnvState, key: jax.Array) -> tuple[jax.Array, ...]:
        def one(carry, _):
            state, memory, begins, alive, key = carry
            key, k_act, k_env = jax.random.split(key, 3)
            obs = env_lib.observe(state)
            memory, policy, _ = network.apply(
                params, memory, (obs[None, None], begins[None, None])
            )
            action = policy.sample(seed=k_act)[0, 0]
            result = env_lib.step(k_env, state, start, action, params_env, STATIC)
            shown = (env_lib.render(state, BLOCK_PIXEL_SIZE_IMG), alive, result.reward)
            carry = (result.state, memory, result.done, alive & ~result.done, key)
            return carry, shown

        carry = (start, empty_memory(1), np.True_, np.True_, key)
        return jax.lax.scan(one, carry, None, steps)[1]

    return jax.jit(play)


def film(player: Callable[..., Any], params: Any, start: EnvState, path: Path) -> dict:
    """Play one clip on a level and write it as an MP4.

    Returns:
        "length" (steps shown), "return" (the game's reward over them) and
        "ended" (whether the episode ended inside the clip).
    """
    import imageio.v2 as imageio

    frames, alive, rewards = (
        np.asarray(part)
        for part in player(params, start, jax.random.PRNGKey(CLIP_SEED))
    )
    length = int(alive.sum())
    path.parent.mkdir(parents=True, exist_ok=True)
    writer = imageio.get_writer(
        path,
        fps=FPS,
        codec="libx264",
        quality=6,
        macro_block_size=1,
        pixelformat="yuv420p",
    )
    try:
        for frame in frames[:length]:
            writer.append_data(frame.repeat(SCALE, axis=0).repeat(SCALE, axis=1))
    finally:
        writer.close()
    return {
        "length": length,
        "return": float(rewards[:length].sum()),
        "ended": length < len(alive),
    }


def iteration_filmer(
    folder: Path, steps: int = CLIP_STEPS
) -> Callable[[int, Any], dict[str, dict]]:
    """Make the function that films a training run after an iteration.

    Returns:
        film_iteration(iteration, runs) -> {"batch_level": clip}. The clip
        holds "path", "kind" (the kind of level, by name), "slot" (its buffer
        slot, -1 if not held) and what `film` returns. The first learner is
        filmed.
    """
    player = make_player(steps)

    def film_iteration(iteration: int, runs: Any) -> dict[str, dict]:
        params = jax.tree_util.tree_map(lambda leaf: leaf[0], runs.params)
        start = jax.tree_util.tree_map(lambda leaf: leaf[0, 0], runs.start)
        path = folder / f"batch_level_iteration_{iteration:04d}.mp4"
        return {
            "batch_level": {
                "path": path,
                "kind": KIND_NAMES[int(runs.kind[0])],
                "slot": int(runs.slot[0, 0]),
                **film(player, params, start, path),
            }
        }

    return film_iteration
