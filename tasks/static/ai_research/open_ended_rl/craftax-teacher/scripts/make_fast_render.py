"""Build common/craftax_teacher/fast_render.py from the installed Craftax renderer.

Author-side tooling. The fast renderer is Craftax's own pixel renderer with
three sections rewritten and every other line copied unchanged, so the copy is
made by program, not by hand:

    experiment/venv/bin/python scripts/make_fast_render.py

checks/test_renderer.py then proves the result draws the same picture.
"""

from __future__ import annotations

import inspect
from pathlib import Path

from craftax.craftax import renderer

TASK = Path(__file__).resolve().parents[1]
OUT = TASK / "common" / "craftax_teacher" / "fast_render.py"

HEADER = '''"""Craftax's pixel renderer, drawing the same picture in less time.

This file is produced by scripts/make_fast_render.py from Craftax 1.7.0's
`make_craftax_pixel_renderer` (MIT licence). Every line is Craftax's own
except three rewritten sections, each marked FAST below:

* map tiles: one texture lookup per tile, in place of one pass over the whole
  picture per block type;
* items: one lookup and one blend, in place of one pass per item type;
* creatures and projectiles: each changes at most one tile, picked by
  comparison on a grid of tiles, in place of a slice written by position.

The arithmetic applied to every pixel is the same, in the same order, so the
picture is identical. Nothing about the game is touched: this only draws.

The picture the rewritten sections produce is held as a finished array (an
optimisation barrier) before Craftax's remaining lines run. Without it, a
processor with AVX-512 compiled the tile lookup and the day-and-night blend as
one loop and rounded the blend differently from Craftax's renderer, by the
last bit of a float.
"""

# ruff: noqa
import jax
import jax.numpy as jnp

from craftax.craftax.constants import *
from craftax.craftax.craftax_state import EnvState
from craftax.craftax.util.game_logic_utils import is_boss_vulnerable


'''

TILES = """        # FAST: map tiles. One lookup per tile.
        def _tiles_to_pixels(tiles):
            return jnp.transpose(tiles, (0, 2, 1, 3, 4)).reshape(
                OBS_DIM[0] * block_pixel_size,
                OBS_DIM[1] * block_pixel_size,
                tiles.shape[-1],
            )

        def _pixels_to_tiles(pixels):
            return jnp.transpose(
                pixels.reshape(
                    OBS_DIM[0],
                    block_pixel_size,
                    OBS_DIM[1],
                    block_pixel_size,
                    pixels.shape[-1],
                ),
                (0, 2, 1, 3, 4),
            )

        map_pixels = jnp.zeros(
            (OBS_DIM[0] * block_pixel_size, OBS_DIM[1] * block_pixel_size, 3),
            dtype=jnp.float32,
        ) + _tiles_to_pixels(textures["block_textures"][map_view])

"""

ITEMS = """        # FAST: items. One lookup and one blend.
        item_tile_textures = textures["full_map_item_textures"][
            :, :block_pixel_size, :block_pixel_size, :
        ]
        item_texture = _tiles_to_pixels(item_tile_textures[item_map_view])
        item_mask = jnp.repeat(
            jnp.repeat(item_map_view >= 1, repeats=block_pixel_size, axis=0),
            repeats=block_pixel_size,
            axis=1,
        )
        item_mask = jnp.repeat(jnp.expand_dims(item_mask, axis=-1), repeats=3, axis=2)
        map_pixels = (
            map_pixels * (1 - item_texture[:, :, 3] * item_mask[:, :, 0])[:, :, None]
        )
        map_pixels = (
            map_pixels
            + item_texture[:, :, :3] * item_mask * item_texture[:, :, 3][:, :, None]
        )

"""

MOBS = """        # FAST: creatures and projectiles, on a grid of tiles.
        map_tiles = _pixels_to_tiles(map_pixels)
        tile_rows = jnp.arange(OBS_DIM[0])[:, None]
        tile_cols = jnp.arange(OBS_DIM[1])[None, :]

        def _blend_into_tile(tiles, texture, texture_alpha, local_position, on_screen):
            row = jnp.clip(local_position[0], 0, OBS_DIM[0] - 1)
            col = jnp.clip(local_position[1], 0, OBS_DIM[1] - 1)

            texture = texture * on_screen

            texture_with_background = 1 - texture_alpha * on_screen

            texture_with_background = texture_with_background * tiles[row, col]

            texture_with_background = texture_with_background + texture * texture_alpha

            chosen = jnp.logical_and(
                on_screen,
                jnp.logical_and(
                    tile_rows == local_position[0], tile_cols == local_position[1]
                ),
            )
            return jnp.where(
                chosen[:, :, None, None, None], texture_with_background, tiles
            )

        def _add_mob_to_tiles(tiles, mobs, texture_name, alpha_texture_name, mob_index):
            local_position = (
                mobs.position[state.player_level, mob_index]
                - state.player_position
                + jnp.ones((2,), dtype=jnp.int32) * (obs_dim_array // 2)
            )
            on_screen = jnp.logical_and(
                local_position >= 0, local_position < obs_dim_array
            ).all()
            on_screen *= mobs.mask[state.player_level, mob_index]

            melee_mob_texture = texture_name[
                mobs.type_id[state.player_level, mob_index]
            ]
            melee_mob_texture_alpha = alpha_texture_name[
                mobs.type_id[state.player_level, mob_index]
            ]
            return _blend_into_tile(
                tiles,
                melee_mob_texture,
                melee_mob_texture_alpha,
                local_position,
                on_screen,
            )

        for mobs, texture_name, alpha_texture_name in (
            (
                state.melee_mobs,
                textures["melee_mob_textures"],
                textures["melee_mob_texture_alphas"],
            ),
            (
                state.passive_mobs,
                textures["passive_mob_textures"],
                textures["passive_mob_texture_alphas"],
            ),
            (
                state.ranged_mobs,
                textures["ranged_mob_textures"],
                textures["ranged_mob_texture_alphas"],
            ),
        ):
            for mob_index in range(mobs.mask.shape[1]):
                map_tiles = _add_mob_to_tiles(
                    map_tiles, mobs, texture_name, alpha_texture_name, mob_index
                )

        def _add_projectile_to_tiles(
            tiles, projectiles, projectile_directions, projectile_index
        ):
PROJECTILE_BODY
            return _blend_into_tile(
                tiles,
                projectile_texture,
                projectile_texture_alpha,
                local_position,
                on_screen,
            )

        for projectiles, projectile_directions in (
            (state.mob_projectiles, state.mob_projectile_directions),
            (state.player_projectiles, state.player_projectile_directions),
        ):
            for projectile_index in range(projectiles.mask.shape[1]):
                map_tiles = _add_projectile_to_tiles(
                    map_tiles, projectiles, projectile_directions, projectile_index
                )

        # The rewritten sections end here. Their picture is held as a finished
        # array, so that Craftax's own arithmetic below is compiled by itself,
        # as it is in Craftax's renderer, and rounds the same on every processor.
        map_pixels = jax.lax.optimization_barrier(_tiles_to_pixels(map_tiles))

"""


def between(lines: list[str], start: str, end: str) -> tuple[int, int]:
    """Return the line span from the one that is `start` up to the one that is `end`.

    Args:
        lines: The source lines.
        start: Stripped text of the first line of the span.
        end: Stripped text of the first line after the span.

    Returns:
        (first index, index after the last). Each marker must occur once.
    """
    first = [i for i, line in enumerate(lines) if line.strip() == start]
    last = [i for i, line in enumerate(lines) if line.strip() == end]
    if len(first) != 1 or len(last) != 1 or first[0] >= last[0]:
        raise SystemExit(f"Renderer source changed near {start!r} or {end!r}")
    return first[0], last[0]


def main() -> None:
    """Assemble the fast renderer and write it."""
    lines = inspect.getsource(renderer.make_craftax_pixel_renderer).splitlines(True)
    tiles = between(lines, "# Render map tiles", "# Items")
    index_maps = between(
        lines, "map_pixels_item_indexes = jnp.repeat(", "# Render player"
    )
    mobs = between(lines, "# Render mobs", "# Apply darkness (underground)")
    body = between(
        lines,
        "def _add_projectile_to_pixels(carry, projectile_index):",
        "projectile_texture = projectile_texture * on_screen",
    )
    # The projectile's position, visibility and turned texture: Craftax's lines.
    projectile = [
        line for line in lines[body[0] + 1 : body[1]] if "= carry" not in line
    ]
    if len(projectile) != body[1] - body[0] - 2:
        raise SystemExit("Renderer source changed in the projectile section")
    source = (
        "".join(lines[: tiles[0]])
        + TILES
        + "".join(lines[tiles[1] : index_maps[0]])
        + ITEMS
        + "".join(lines[index_maps[1] : mobs[0]])
        + MOBS.replace("PROJECTILE_BODY\n", "".join(projectile))
        + "".join(lines[mobs[1] :])
    )
    source = source.replace(
        "def make_craftax_pixel_renderer(block_pixel_size, do_night_noise=True):",
        "def make_fast_pixel_renderer(block_pixel_size, do_night_noise=True):",
    )
    if "make_fast_pixel_renderer" not in source:
        raise SystemExit("Renderer source changed at its first line")
    OUT.write_text(HEADER + source)
    print(f"wrote {OUT} ({len(source.splitlines())} lines)")


if __name__ == "__main__":
    main()
