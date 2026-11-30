"""Structure baseline maker.

The textbook twin with the maker's rule switches and single-door hinge side
copied in. It knows how this maker divides every unit and where each switch
sits, and nothing about its sizes or opening limits: every continuous
constant and joint limit stays at the textbook value. Its block scores are the
second prior of the reward, so reading the layouts alone earns nothing.
"""

from __future__ import annotations

import maker
import textbook

RULE_NAMES = (
    "BASE_TWO_DOORS",
    "BASE_DRAWER",
    "WALL_FLAP_BELOW",
    "WALL_TWO_DOORS",
    "TALL_STACK_ABOVE",
    "TALL_TWO_ACROSS",
    "UPSTAND_FROM",
    "SEAM_FROM",
    "TABLE_LEGS_FROM",
    "TABLE_STRETCHERS_FROM",
    "CHAIR_FOUR_SLATS_FROM",
    "CHAIR_STRETCHER_FROM",
    "BOOKCASE_DIVIDER_FROM",
    "SINGLE_HINGE",
)


class Structure(textbook.Textbook):
    name = "structure"


for _name in RULE_NAMES:
    setattr(Structure, _name, getattr(maker.Maker, _name))


STRUCTURE = Structure()


def build(family: str, params: dict, materials: dict | None = None):
    return STRUCTURE.build(family, params, materials)
