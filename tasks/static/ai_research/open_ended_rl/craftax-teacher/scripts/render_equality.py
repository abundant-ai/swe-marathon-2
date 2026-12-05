"""Compare the fast renderer with Craftax's own, pixel for pixel. Author-side.

Plays random actions on levels spread over all nine floors, with bows, arrows
and spells in hand so projectiles fly, and draws every state with both
renderers at the learner's tile size and at the film's. Daylight and sleep
are also randomised for the drawing, so night and sleep are covered. Prints
one JSON object: the largest difference seen and how often each drawn feature
occurred.

    python scripts/render_equality.py [ENVS] [STEPS]
"""

from __future__ import annotations

import json
import sys

import jax
import jax.numpy as jnp
from craftax.craftax.constants import (
    BLOCK_PIXEL_SIZE_AGENT,
    BLOCK_PIXEL_SIZE_IMG,
    OBS_DIM,
)
from craftax.craftax.craftax_state import EnvParams, StaticEnvParams
from craftax.craftax.game_logic import craftax_step
from craftax.craftax.renderer import make_craftax_pixel_renderer
from craftax_teacher import env as env_lib
from craftax_teacher import levels
from craftax_teacher.fast_render import make_fast_pixel_renderer


def compare(envs: int, steps: int, seed: int = 0) -> dict:
    """Play `steps` random steps in `envs` worlds and compare both renderers.

    Args:
        envs: Worlds played side by side, spread over the nine floors.
        steps: Random actions per world.
        seed: Seed for worlds, actions and the drawing's daylight.

    Returns:
        The largest absolute difference between the two renderers' raw
        output at each tile size, the number of pictures compared, and how
        many of them showed creatures, projectiles, night, sleep and floors
        below the surface.
    """
    params, static = EnvParams(), StaticEnvParams()
    stocked = {
        name: 6 for name in ("wood", "stone", "coal", "iron", "arrows", "torches")
    }
    stocked.update(bow=1, pickaxe=2, sword=2, books=2)
    specs = [
        levels.level_from_dict({"floor": i % levels.NUM_FLOORS, "inventory": stocked})
        for i in range(envs)
    ]
    spec = jax.tree_util.tree_map(lambda *leaves: jnp.stack(leaves), *specs)
    keys = jax.random.split(jax.random.PRNGKey(seed), envs)
    build = jax.vmap(levels.build_level, in_axes=(0, 0, None, None))
    states = jax.jit(lambda s, k: build(s, k, params, static))(spec, keys)
    step = jax.vmap(lambda k, s, a: craftax_step(k, s, a, params, static)[0])
    sizes = (BLOCK_PIXEL_SIZE_AGENT, BLOCK_PIXEL_SIZE_IMG)
    # Tiles in the map view plus the inventory rows below it.
    OBS = (OBS_DIM[0] + 4, OBS_DIM[1])
    theirs = [jax.vmap(make_craftax_pixel_renderer(size)) for size in sizes]
    ours = [jax.vmap(make_fast_pixel_renderer(size)) for size in sizes]

    def visible(state, mobs):
        offset = mobs.position[state.player_level] - state.player_position
        near = (jnp.abs(offset[:, 0]) <= 4) & (jnp.abs(offset[:, 1]) <= 5)
        return (near & mobs.mask[state.player_level]).sum()

    def as_bytes(pixels):
        return jnp.clip(pixels, 0.0, 255.0).astype(jnp.uint8)

    def play(carry, key):
        states, worst, unequal, seen = carry
        k_act, k_env, k_light, k_sleep = jax.random.split(key, 4)
        actions = jax.random.randint(k_act, (envs,), 0, env_lib.NUM_ACTIONS)
        states = step(jax.random.split(k_env, envs), states, actions)
        drawn = states.replace(
            light_level=jax.random.uniform(k_light, (envs,)),
            is_sleeping=jax.random.bernoulli(k_sleep, 0.2, (envs,)),
        )
        pairs = [(a(drawn), b(drawn)) for a, b in zip(theirs, ours, strict=True)]
        worst = jnp.maximum(worst, jnp.stack([jnp.abs(a - b).max() for a, b in pairs]))
        # Per tile size: raw values that differ, bytes that differ once the
        # picture is cut to uint8, and the largest gap between such bytes.
        gaps = [
            jnp.abs(as_bytes(a).astype(jnp.int32) - as_bytes(b).astype(jnp.int32))
            for a, b in pairs
        ]
        unequal = jnp.stack(
            [
                unequal[0] + jnp.stack([(a != b).sum() for a, b in pairs]),
                unequal[1] + jnp.stack([(gap > 0).sum() for gap in gaps]),
                jnp.maximum(unequal[2], jnp.stack([gap.max() for gap in gaps])),
            ]
        )
        creatures = sum(
            jax.vmap(visible)(drawn, mobs)
            for mobs in (drawn.melee_mobs, drawn.passive_mobs, drawn.ranged_mobs)
        )
        shots = sum(
            jax.vmap(visible)(drawn, mobs)
            for mobs in (drawn.mob_projectiles, drawn.player_projectiles)
        )
        seen = seen + jnp.stack(
            [
                (creatures > 0).sum(),
                (creatures > 1).sum(),
                (shots > 0).sum(),
                ((drawn.light_level < 0.5) & (drawn.player_level == 0)).sum(),
                drawn.is_sleeping.sum(),
                (drawn.player_level > 0).sum(),
            ]
        )
        return (states, worst, unequal, seen), None

    start = (
        states,
        jnp.zeros(2),
        jnp.zeros((3, 2), jnp.int32),
        jnp.zeros(6, jnp.int32),
    )
    run = jax.jit(lambda carry, k: jax.lax.scan(play, carry, k))
    (final, worst, unequal, seen), _ = run(
        start, jax.random.split(jax.random.PRNGKey(seed + 1), steps)
    )
    # The uint8 pictures the learner and the film receive.
    same_bytes = bool(
        jnp.all(
            jax.jit(jax.vmap(env_lib.observe))(final)
            == jnp.clip(theirs[0](final), 0.0, 255.0).astype(jnp.uint8)
        )
    )
    names = (
        "creature",
        "two_creatures",
        "projectile",
        "night",
        "asleep",
        "below_surface",
    )
    return {
        "pictures": envs * steps,
        "largest_difference": {
            str(size): float(w) for size, w in zip(sizes, worst, strict=True)
        },
        "values_compared": {
            str(size): envs * steps * 3 * OBS[0] * OBS[1] * size * size
            for size in sizes
        },
        "values_differing": {
            str(size): int(n) for size, n in zip(sizes, unequal[0], strict=True)
        },
        "bytes_differing": {
            str(size): int(n) for size, n in zip(sizes, unequal[1], strict=True)
        },
        "largest_byte_difference": {
            str(size): int(n) for size, n in zip(sizes, unequal[2], strict=True)
        },
        "learner_pictures_identical": same_bytes,
        "pictures_showing": {name: int(n) for name, n in zip(names, seen, strict=True)},
        "device": str(jax.devices()[0]),
    }


if __name__ == "__main__":
    arguments = [int(value) for value in sys.argv[1:3]]
    print(json.dumps(compare(*(arguments or [36, 200]))), flush=True)
