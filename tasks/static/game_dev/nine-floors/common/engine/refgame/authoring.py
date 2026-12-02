"""Authoring helpers: generated worlds and the blank level, exported as level files."""

import argparse
import json
from pathlib import Path

import jax
import jax.numpy as jnp

from . import levels
from .constants import BlockType
from .state import EnvState
from .world_gen.world_gen import generate_world

_generate = jax.jit(lambda key: generate_world(key, levels.PARAMS, levels.STATIC))


def world(seed: int) -> EnvState:
    """Generate the nine floors of a new game.

    Args:
        seed: World seed.

    Returns:
        The opening position of that world.
    """
    return _generate(jax.random.PRNGKey(seed))


def blank() -> EnvState:
    """An empty, fully lit world for staging positions by hand.

    Returns:
        A world of open ground on every floor with the player in the centre of the surface.
    """
    state = world(0)
    ground = jnp.full(state.map.shape, BlockType.PATH.value, state.map.dtype)
    ground = ground.at[0].set(BlockType.GRASS.value)
    corner = jnp.zeros_like(state.down_ladders)
    return state.replace(
        map=ground,
        item_map=jnp.zeros_like(state.item_map),
        light_map=jnp.ones_like(state.light_map),
        down_ladders=corner,
        up_ladders=corner,
    )


def export(directory: Path, seeds: list[int]) -> None:
    """Write the blank level and one level per generated world.

    Args:
        directory: Destination folder.
        seeds: World seeds to export.
    """
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "blank.json").write_text(json.dumps(levels.dump(blank())))
    for seed in seeds:
        (directory / f"world-{seed}.json").write_text(
            json.dumps(levels.dump(world(seed)))
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--seeds", type=int, nargs="+", required=True)
    args = parser.parse_args()
    export(args.directory, args.seeds)
