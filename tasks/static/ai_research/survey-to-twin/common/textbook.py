"""Textbook baseline maker.

Same builders and output format as the hidden maker, with the round,
catalogue-standard constants and switches a model would write from general
knowledge. Its block scores are one of the two priors of the reward's
correction (the other is the structure baseline). Every ledger constant and switch of
the maker sits at least three tolerances away from the value here.
"""

from __future__ import annotations

import maker


class Textbook(maker.Maker):
    name = "textbook"

    T = 0.018
    DOOR_T = 0.018
    REV = 0.003
    PLINTH = 0.10
    PLINTH_SET = 0.05
    SHELF_SET = 0.02
    CAB_SHELF_SET = 0.02
    BACK_T = 0.006

    BAR_LEN = 0.16
    BAR_TOP_OFFSET = 0.06
    WALL_BAR_BOTTOM = 0.05
    BAR_FIXED_Z = 1.00
    FLAP_BAR_OFFSET = 0.05
    BAR_EDGE = 0.05
    BAR_STANDOFF = 0.03
    BAR_SECTION = 0.010

    DRAWER_FRONT = 0.14
    RUNNER_EXT = 0.75
    BASE_DOOR_DEG = 110.0
    WALL_DOOR_DEG = 110.0
    TALL_DOOR_DEG = 110.0
    FLAP_DEG = 90.0
    SINGLE_HINGE = "left"
    TALL_UPPER = 0.60

    BASE_TWO_DOORS = 0.60
    BASE_DRAWER = 0.75
    WALL_FLAP_BELOW = 0.50
    WALL_TWO_DOORS = 0.60
    TALL_STACK_ABOVE = 2.00
    TALL_TWO_ACROSS = 0.80
    UPSTAND_FROM = 0.60
    SEAM_FROM = 3.00
    TABLE_LEGS_FROM = 1.20
    TABLE_STRETCHERS_FROM = 1.80
    CHAIR_FOUR_SLATS_FROM = 0.48
    CHAIR_STRETCHER_FROM = 0.50
    BOOKCASE_DIVIDER_FROM = 0.90
    SHELF_PITCH = 0.32

    UPSTAND_H = 0.10
    UPSTAND_T = 0.012
    SEAM_FRAC = 0.5

    TOP_T = 0.030
    LEG = 0.050
    LEG_INSET = 0.05
    PEDESTAL_COL = 0.10
    PEDESTAL_FOOT = 0.50
    FOOT_T = 0.03
    STRETCHER_Z = 0.15
    STRETCHER_H = 0.05
    STRETCHER_T = 0.02

    SEAT_D = 0.42
    SEAT_T = 0.020
    CHAIR_LEG = 0.040
    SLAT_W = 0.05
    SLAT_T = 0.015
    BACK_RAIL_H = 0.06
    LOW_RAIL_Z = 0.10
    LOW_RAIL_H = 0.04
    BACK_RAIL_T = 0.025
    CH_STR_Z = 0.15
    CH_STR_H = 0.02
    CH_STR_T = 0.02


TEXTBOOK = Textbook()


def build(family: str, params: dict, materials: dict | None = None):
    return TEXTBOOK.build(family, params, materials)
