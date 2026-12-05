"""Levels as data: a level is one whole Craftax world state.

`random_level` draws one from the game's own generator. `validate` makes any
proposed state legal. `fingerprint` tells whether two levels are the same.
BOUNDS gives the legal range of every numeric field, by its path in the state.
"""

from __future__ import annotations

import functools

import jax
import jax.numpy as jnp
import numpy as np
from craftax.craftax.constants import Achievement, BlockType, ItemType
from craftax.craftax.craftax_state import EnvParams, EnvState, StaticEnvParams
from craftax.craftax.game_logic import calculate_inventory_achievements
from craftax.craftax.world_gen.world_gen import generate_world

NUM_ACHIEVEMENTS = len(Achievement)
STATIC = StaticEnvParams()
_EDGE = STATIC.map_size[0] - 1
_MOBS = (
    "melee_mobs",
    "passive_mobs",
    "ranged_mobs",
    "mob_projectiles",
    "player_projectiles",
)
_COUNTS = (
    "wood",
    "stone",
    "coal",
    "iron",
    "diamond",
    "sapling",
    "arrows",
    "torches",
    "ruby",
    "sapphire",
)
BOUNDS: dict[str, tuple[float, float]] = {
    ".map": (0, len(BlockType) - 1),
    ".item_map": (0, len(ItemType) - 1),
    ".light_map": (0, 1),
    ".down_ladders": (0, _EDGE),
    ".up_ladders": (0, _EDGE),
    ".monsters_killed": (0, 1000),
    ".player_position": (0, _EDGE),
    ".player_level": (0, STATIC.num_levels - 1),
    ".player_direction": (1, 4),
    ".player_health": (1, 13),
    ".player_food": (1, 17),
    ".player_drink": (1, 17),
    ".player_energy": (1, 17),
    ".player_mana": (0, 21),
    ".player_recover": (-100, 100),
    ".player_hunger": (-100, 100),
    ".player_thirst": (-100, 100),
    ".player_fatigue": (-100, 100),
    ".player_recover_mana": (-100, 100),
    ".player_xp": (0, 100),
    ".player_dexterity": (1, 5),
    ".player_strength": (1, 5),
    ".player_intelligence": (1, 5),
    **{f".inventory.{name}": (0, 99) for name in _COUNTS},
    ".inventory.pickaxe": (0, 4),
    ".inventory.sword": (0, 4),
    ".inventory.bow": (0, 1),
    ".inventory.books": (0, 9),
    ".inventory.armour": (0, 2),
    ".inventory.potions": (0, 9),
    **{f".{group}.position": (0, _EDGE) for group in _MOBS},
    **{f".{group}.health": (0, 100) for group in _MOBS},
    **{f".{group}.attack_cooldown": (0, 100) for group in _MOBS},
    **{f".{group}.type_id": (0, 7) for group in _MOBS},
    ".mob_projectile_directions": (-1, 1),
    ".player_projectile_directions": (-1, 1),
    ".growing_plants_positions": (0, _EDGE),
    ".growing_plants_age": (0, 10000),
    ".potion_mapping": (0, 5),
    ".sword_enchantment": (0, 2),
    ".bow_enchantment": (0, 2),
    ".armour_enchantments": (0, 2),
    ".boss_progress": (0, 8),
    ".boss_timesteps_to_spawn_this_round": (0, 1000),
    ".light_level": (0, 1),
}


class LevelShapeError(ValueError):
    """A proposed level does not have the fields and shapes of a world state."""


def random_level(key: jax.Array) -> EnvState:
    """Draw one level from the game's own generator: the real game."""
    return generate_world(key, EnvParams(), STATIC)


@functools.cache
def template() -> EnvState:
    """Return the shapes and types of one level, without building a world."""
    return jax.eval_shape(random_level, jax.random.PRNGKey(0))


def _paths(level: EnvState) -> list[tuple[str, jax.Array]]:
    """List a level's leaves with their paths, in tree order."""
    return [
        (jax.tree_util.keystr(path), leaf)
        for path, leaf in jax.tree_util.tree_leaves_with_path(level)
    ]


def validate(level: EnvState, key: jax.Array) -> EnvState:
    """Make one proposed level legal.

    Every numeric field is cleared of NaN and clipped to BOUNDS, every field
    takes its own type, the step counter and achievements are cleared, the
    random state is set from `key`, and what the inventory implies is marked
    as unlocked.

    Raises:
        LevelShapeError: The level's fields or shapes are not a world state's.
    """
    wanted = template()
    if jax.tree_util.tree_structure(level) != jax.tree_util.tree_structure(wanted):
        raise LevelShapeError(
            "generate must return a Craftax world state with the same fields "
            "as its parent"
        )
    leaves = []
    for (path, leaf), (_, spec) in zip(_paths(level), _paths(wanted), strict=True):
        leaf = jnp.asarray(leaf)
        if leaf.shape != spec.shape:
            raise LevelShapeError(
                f"generate returned {path[1:]} with shape {leaf.shape}; a "
                f"level's is {spec.shape}"
            )
        if path in BOUNDS:
            low, high = BOUNDS[path]
            leaf = jnp.clip(
                jnp.nan_to_num(leaf, nan=low, posinf=high, neginf=low), low, high
            )
        leaves.append(leaf.astype(spec.dtype))
    made = jax.tree_util.tree_unflatten(jax.tree_util.tree_structure(wanted), leaves)
    made = made.replace(
        achievements=jnp.zeros(NUM_ACHIEVEMENTS, bool),
        timestep=jnp.zeros((), wanted.timestep.dtype),
        state_rng=jnp.asarray(key, wanted.state_rng.dtype),
    )
    return calculate_inventory_achievements(made)


@functools.cache
def _multipliers(size: int) -> np.ndarray:
    """Return two fixed rows of odd 32-bit multipliers for `fingerprint`."""
    drawn = np.random.default_rng(20261205).integers(0, 2**32, (2, size), np.uint64)
    return (drawn | 1).astype(np.uint32)


def fingerprint(level: EnvState) -> jax.Array:
    """Reduce one level to two 32-bit numbers that equal levels share.

    Everything but the random state counts, so a level that differs from
    another only there is the same level.
    """
    parts = []
    for path, leaf in _paths(level):
        if path == ".state_rng":
            continue
        leaf = jnp.asarray(leaf)
        if jnp.issubdtype(leaf.dtype, jnp.floating):
            leaf = jax.lax.bitcast_convert_type(leaf.astype(jnp.float32), jnp.uint32)
        parts.append(leaf.astype(jnp.uint32).ravel())
    flat = jnp.concatenate(parts)
    return (flat[None, :] * jnp.asarray(_multipliers(flat.shape[0]))).sum(axis=1)


def describe(level: EnvState) -> dict[str, object]:
    """Summarise one level in plain values, for reading a replay buffer."""
    level = jax.tree_util.tree_map(np.asarray, level)
    floor = int(level.player_level)
    blocks = np.bincount(level.map[floor].ravel(), minlength=len(BlockType))
    return {
        "floor": floor,
        "position": level.player_position.tolist(),
        "health": float(level.player_health),
        "inventory": {
            name: np.asarray(value).tolist()
            for name, value in vars(level.inventory).items()
            if np.asarray(value).any()
        },
        "blocks_on_floor": {
            block.name: int(blocks[block.value])
            for block in BlockType
            if blocks[block.value]
        },
    }
