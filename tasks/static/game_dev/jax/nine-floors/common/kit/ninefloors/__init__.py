"""Nine Floors: the names used by levels and inputs, and a client for the original game.

from ninefloors import Reference, ACTIONS, ROLLS

game = Reference(level)                 # same calls as your own Game
reward, done = game.step(ACTIONS["interact"], [0.5] * ROLLS)
picture = game.frame()                  # (208, 176, 3) uint8
"""

from .names import (
    ACHIEVEMENTS,
    ACTIONS,
    ELEMENTS,
    FACINGS,
    FLOORS,
    FRAME_SHAPE,
    ITEMS,
    PLANT_SLOTS,
    POTIONS,
    PROJECTILE_SLOTS,
    PROJECTILES,
    ROLLS,
    SIZE,
    SLOTS,
    SPECIES,
    SPELLS,
    TILES,
)
from .reference import Reference, compare, ping, play

__all__ = [
    "ACHIEVEMENTS",
    "ACTIONS",
    "ELEMENTS",
    "FACINGS",
    "FLOORS",
    "FRAME_SHAPE",
    "ITEMS",
    "PLANT_SLOTS",
    "POTIONS",
    "PROJECTILES",
    "PROJECTILE_SLOTS",
    "ROLLS",
    "SIZE",
    "SLOTS",
    "SPECIES",
    "SPELLS",
    "TILES",
    "Reference",
    "compare",
    "ping",
    "play",
]
