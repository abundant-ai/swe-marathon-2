"""Record one whole real-game episode of a trained learner as a video.

CHUNK steps are played per compiled call and their frames go to the encoder
one chunk at a time. Each rendered pixel becomes SCALE x SCALE in the video.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

CHUNK = 256
SCALE = 3
FPS = 15


def record_episode(
    params: Any, worlds_seed: int, worlds: int, path: Path, max_steps: int
) -> dict:
    """Play the first evaluation world from its first step to its end and film it.

    The learner acts on its own small picture, as in scoring; the video shows
    the same states with Craftax's 16-pixel tiles.

    Args:
        params: One trained learner's weights (no learner axis).
        worlds_seed: Seed of the evaluation worlds.
        worlds: How many evaluation worlds there are.
        path: Where to write the MP4.
        max_steps: Steps after which the episode is cut, as in scoring.

    Returns:
        The episode's length in steps, its return in the game's reward, the
        achievements unlocked, whether it ended inside the cap, and the
        video's frame size, frame rate and size in bytes.
    """
    import imageio.v2 as imageio
    import jax
    import numpy as np
    from craftax.craftax.constants import BLOCK_PIXEL_SIZE_IMG
    from craftax.craftax.craftax_state import EnvParams
    from craftax_teacher import env as env_lib
    from craftax_teacher.levels import STATIC, random_level
    from craftax_teacher.student import ActorCriticRNN, empty_memory

    from verifier.evaluate import ACHIEVEMENT_NAMES

    network = ActorCriticRNN(env_lib.NUM_ACTIONS)
    params_env = EnvParams()
    key = jax.random.PRNGKey(worlds_seed)
    start = random_level(jax.random.split(key, worlds)[0])

    def play(carry, _):
        state, memory, begins, alive, key = carry
        key, k_act, k_env = jax.random.split(key, 3)
        obs = env_lib.observe(state)
        memory, policy, _ = network.apply(
            params, memory, (obs[None, None], begins[None, None])
        )
        action = policy.sample(seed=k_act)[0, 0]
        result = env_lib.step(k_env, state, start, action, params_env, STATIC)
        shown = (
            env_lib.render(state, BLOCK_PIXEL_SIZE_IMG),
            alive,
            result.reward,
            result.achievements,
        )
        carry = (result.state, memory, result.done, alive & ~result.done, key)
        return carry, shown

    chunk = jax.jit(lambda carry: jax.lax.scan(play, carry, None, CHUNK))
    carry = (start, empty_memory(1), np.True_, np.True_, key)
    steps, total, unlocked, ended = (
        0,
        0.0,
        np.zeros(len(ACHIEVEMENT_NAMES), bool),
        False,
    )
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
        while steps < max_steps and not ended:
            carry, (frames, alive, rewards, achievements) = chunk(carry)
            alive = np.asarray(alive)
            count = min(int(alive.sum()), max_steps - steps)
            for frame in np.asarray(frames[:count]):
                writer.append_data(frame.repeat(SCALE, axis=0).repeat(SCALE, axis=1))
            if count:
                total += float(np.asarray(rewards[:count]).sum())
                unlocked = np.asarray(achievements[count - 1])
            steps += count
            ended = not bool(np.asarray(carry[3]))
    finally:
        writer.close()
    return {
        "file": path.name,
        "steps": steps,
        "return": round(total, 3),
        "achievements": [
            name for name, got in zip(ACHIEVEMENT_NAMES, unlocked, strict=True) if got
        ],
        "ended": ended,
        "frame": [frames.shape[1] * SCALE, frames.shape[2] * SCALE],
        "fps": FPS,
        "bytes": path.stat().st_size,
    }
