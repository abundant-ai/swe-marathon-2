"""The fixed game configuration, seeded worlds, and player observations."""

from collections.abc import Callable
from functools import lru_cache

import jax
import jax.numpy as jnp

from .graphics import make_pixel_renderer, render_symbolic
from .state import EnvParams, EnvState, StaticEnvParams
from .world_gen.world_gen import generate_world

PARAMS = EnvParams()
STATIC = StaticEnvParams()
TILE_SIZE = 16


@jax.jit
def reset(key: jax.Array) -> EnvState:
    """Create all nine floors of a new episode from a two-word key.

    Args:
        key: A uint32 JAX PRNG key of shape (2,).

    Returns:
        A new surface player and the complete nine-floor world state.
    """
    return generate_world(key, PARAMS, STATIC)


@lru_cache(maxsize=2)
def _cached_renderer(tile_size: int) -> Callable[[EnvState], jax.Array]:
    """Build sprite textures once on the host and compile the state-to-RGB pass.

    Args:
        tile_size: Static sprite resolution for a player window or recorder.

    Returns:
        A compiled RGB renderer for that resolution.
    """
    return jax.jit(make_pixel_renderer(tile_size))


def pixels(state: EnvState, tile_size: int = TILE_SIZE) -> jax.Array:
    """Draw the player's view and inventory.

    Args:
        state: Current world and player state.
        tile_size: Width and height of a native tile, 16 for recording or 64 for human play.

    Returns:
        RGB bytes with 13 tile rows and 11 tile columns.
    """
    with jax.ensure_compile_time_eval():
        render = _cached_renderer(tile_size)
    return render(state).astype(jnp.uint8)


observe = jax.jit(render_symbolic)
