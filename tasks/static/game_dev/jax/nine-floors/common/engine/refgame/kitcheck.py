"""Build-time check: the public names match the game they describe."""

import ninefloors

from . import levels
from .constants import Action
from .game import ACTIONS, FRAME_SHAPE, ROLLS

RENAMED = {"noop": "wait", "do": "interact"}


def check() -> None:
    """Compare every public table with the engine's.

    Raises:
        AssertionError: A public name or size disagrees with the game.
    """
    actions = {RENAMED.get(a.name.lower(), a.name.lower()): a.value for a in Action}
    assert ninefloors.ACTIONS == actions and len(actions) == ACTIONS
    assert ninefloors.ROLLS == ROLLS and tuple(ninefloors.FRAME_SHAPE) == FRAME_SHAPE
    assert ninefloors.TILES == {s: b.name.lower() for s, b in levels.TILES.items()}
    assert tuple(ninefloors.ITEMS) == tuple(levels.ITEMS)
    assert (
        ninefloors.FACINGS == levels.FACINGS and ninefloors.ELEMENTS == levels.ELEMENTS
    )
    assert ninefloors.SPELLS == levels.SPELLS and ninefloors.POTIONS == levels.POTIONS
    assert ninefloors.SPECIES == levels.SPECIES and ninefloors.SLOTS == levels.SLOTS
    assert ninefloors.PROJECTILES == levels.PROJECTILES
    assert ninefloors.PROJECTILE_SLOTS == levels.PROJECTILE_SLOTS
    assert ninefloors.PLANT_SLOTS == levels.PLANTS
    assert ninefloors.ACHIEVEMENTS == levels.ACHIEVEMENTS
    assert ninefloors.SIZE == levels.SIZE and ninefloors.FLOORS == levels.FLOORS


if __name__ == "__main__":
    check()
